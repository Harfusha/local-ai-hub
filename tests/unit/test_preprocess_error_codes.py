import errno
import sqlite3

import pytest

from local_ai_hub.preprocess_status import _preprocess_error_code, _project_recovery_action
from local_ai_hub.preprocess_write_actor import BatchRolledBackError, WriteOutcomeUnknown


@pytest.mark.parametrize(("error", "code"), [
    (PermissionError("private path"), "access_denied"),
    (FileNotFoundError("private path"), "file_not_found"),
    (TimeoutError("private endpoint"), "operation_timeout"),
    (OSError(errno.ENOSPC, "private path"), "storage_full"),
    (RuntimeError("private message"), None),
])
def test_preprocess_errors_are_classified_without_messages(error, code):
    assert _preprocess_error_code(error) == code


@pytest.mark.parametrize(("sqlite_code", "code"), [
    (sqlite3.SQLITE_FULL, "storage_full"),
    (sqlite3.SQLITE_BUSY, "storage_busy"),
    (sqlite3.SQLITE_LOCKED, "storage_busy"),
    (sqlite3.SQLITE_CORRUPT, "storage_corrupt"),
    (sqlite3.SQLITE_NOTADB, "storage_corrupt"),
])
def test_sqlite_errors_use_safe_codes(sqlite_code, code):
    error = sqlite3.OperationalError("private database path")
    error.sqlite_errorcode = sqlite_code
    assert _preprocess_error_code(error) == code


def test_explicit_error_code_and_unknown_outcome_take_precedence():
    error = PermissionError("private path")
    error.error_code = "rag_outcome_unknown"
    code = _preprocess_error_code(error)
    assert code == "rag_outcome_unknown"
    assert _project_recovery_action("error", True, code, 0, 0) == "inspect_unknown_outcome"


def test_write_actor_preserves_storage_and_unknown_outcomes():
    wrapped = BatchRolledBackError("private path", cause_sqlite_code=sqlite3.SQLITE_FULL | (1 << 8))
    assert _preprocess_error_code(wrapped) == "storage_full"
    assert _preprocess_error_code(WriteOutcomeUnknown("private path")) == "write_outcome_unknown"
