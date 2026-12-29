import sqlite3
from types import SimpleNamespace

from local_ai_hub import http_server


def test_unavailable_recovery_journal_is_terminal_and_not_retryable():
    response_factory = getattr(http_server, "_recovery_claim_failure_response", None)
    assert callable(response_factory), "recovery claim failures need a typed response contract"

    response = response_factory(
        SimpleNamespace(_journal_unavailable=True),
        sqlite3.DatabaseError("private internal detail"),
    )

    assert response["status_code"] == 503
    assert response["error_code"] == "request_journal_unavailable"
    assert response["error"] == "request was not dispatched because recovery journal is unavailable"
    assert response["terminal"] is True
    assert response["retryable"] is False
    assert response["outcome_unknown"] is False
    assert "private internal detail" not in str(response)


def test_transient_recovery_journal_lock_is_retryable_with_backoff():
    response_factory = getattr(http_server, "_recovery_claim_failure_response", None)
    assert callable(response_factory), "recovery claim failures need a typed response contract"

    response = response_factory(
        SimpleNamespace(_journal_unavailable=False),
        sqlite3.OperationalError("database is locked"),
    )

    assert response["status_code"] == 503
    assert response["error_code"] == "request_journal_busy"
    assert response["terminal"] is False
    assert response["retryable"] is True
    assert response["retry_after_seconds"] == 1
    assert response["outcome_unknown"] is False


def test_invalid_recovery_claim_is_terminal_without_internal_details():
    response_factory = getattr(http_server, "_recovery_claim_failure_response", None)
    assert callable(response_factory), "recovery claim failures need a typed response contract"

    response = response_factory(
        SimpleNamespace(_journal_unavailable=False),
        invalid_claim=True,
    )

    assert response["status_code"] == 503
    assert response["error_code"] == "request_journal_invalid"
    assert response["terminal"] is True
    assert response["retryable"] is False
    assert response["outcome_unknown"] is False


def test_claim_time_storage_failure_has_bounded_reason_without_changing_latch():
    for code in (sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_READONLY,
                 sqlite3.SQLITE_IOERR_WRITE, sqlite3.SQLITE_READONLY_CANTLOCK):
        recovery = SimpleNamespace(_journal_unavailable=False, _journal_unavailable_code=None)
        error = sqlite3.OperationalError("private storage path")
        error.sqlite_errorcode = code
        before = vars(recovery).copy()
        response = http_server._recovery_claim_failure_response(recovery, error)
        assert response == {
            "success": False, "status_code": 503, "outcome_unknown": False,
            "error_code": "request_journal_error", "journal_reason_code": "storage_unavailable",
            "error": "request was not dispatched because recovery journal failed",
            "terminal": True, "retryable": False,
        }
        assert "private" not in repr(response)
        assert vars(recovery) == before


def test_claim_time_storage_reason_requires_exact_sqlite_code():
    failures = [
        sqlite3.DatabaseError("disk is full"),
        sqlite3.OperationalError("private error"),
        sqlite3.DatabaseError("private error"),
        RuntimeError("private error"),
        sqlite3.DatabaseError("private error"),
    ]
    failures[1].sqlite_errorcode = sqlite3.SQLITE_CORRUPT
    failures[2].sqlite_errorcode = str(sqlite3.SQLITE_FULL)
    failures[3].sqlite_errorcode = sqlite3.SQLITE_FULL
    failures[4].sqlite_errorcode = True
    for error in failures:
        response = http_server._recovery_claim_failure_response(
            SimpleNamespace(_journal_unavailable=False), error,
        )
        assert response["error_code"] == "request_journal_error"
        assert "journal_reason_code" not in response
        assert response["terminal"] is True and response["retryable"] is False
        assert response["outcome_unknown"] is False


def test_claim_time_storage_failure_does_not_replace_persistent_reason():
    error = sqlite3.OperationalError("private storage path")
    error.sqlite_errorcode = sqlite3.SQLITE_FULL
    recovery = SimpleNamespace(_journal_unavailable=True, _journal_unavailable_code="database_missing")
    response = http_server._recovery_claim_failure_response(recovery, error)
    assert response["error_code"] == "request_journal_unavailable"
    assert response["journal_reason_code"] == "database_missing"
    assert response["terminal"] is True and response["retryable"] is False
    assert response["outcome_unknown"] is False
    assert recovery._journal_unavailable is True
