import sqlite3
from dataclasses import dataclass

import pytest

from local_ai_hub.resilience import RecoveryJournal


@pytest.mark.parametrize("committed", [False, True])
def test_completion_io_failure_during_claim_blocks_dispatch_and_never_replays(
    tmp_path, monkeypatch, committed,
):
    journal = RecoveryJournal(tmp_path)
    assert journal.begin("first", action="edit", payload={})["claimed"]
    write = journal._write_completion_batch
    fingerprint = journal.fingerprint_payload
    attempts = []

    def fail(batch):
        attempts.append(len(batch))
        if committed:
            write(batch)
        error = sqlite3.OperationalError("disk I/O error: private-path")
        error.sqlite_errorcode = sqlite3.SQLITE_IOERR_WRITE
        raise error from OSError("private-path")

    def concurrent_failure(payload):
        journal.finish("first", True, response={"ok": True})
        with journal._changed:
            assert journal._changed.wait_for(lambda: not journal._writer_running, timeout=5)
        return fingerprint(payload)

    monkeypatch.setattr(journal, "_write_completion_batch", fail)
    monkeypatch.setattr(journal, "fingerprint_payload", concurrent_failure)
    try:
        with pytest.raises(sqlite3.DatabaseError, match="refusing mutation dispatch"):
            journal.begin("second", action="edit", payload={})
        status = journal.status()
        assert not status["journal_available"]
        assert status["journal_unavailable_code"] == "completion_write_failed"
        assert status["writer_error_type"] == "OperationalError"
        assert status["writer_sqlite_errorcode"] == sqlite3.SQLITE_IOERR_WRITE
        assert "private-path" not in repr(status)
        assert journal._writer_error.__traceback__ is None
        assert journal._writer_error.__cause__ is None
        assert journal._writer_error.__context__ is None
        assert journal._retained_completion_bytes == 0
    finally:
        journal.close()
    assert attempts == [1]

    restarted = RecoveryJournal(tmp_path)
    try:
        assert restarted.lookup_metadata("second", action="edit") is None
        duplicate = restarted.begin("first", action="edit", payload={})
        assert not duplicate["claimed"]
        if committed:
            assert duplicate["state"] == "done"
            assert duplicate["response"] == {"ok": True}
        else:
            assert duplicate["state"] == "abandoned"
            assert duplicate["outcome_unknown"]
    finally:
        restarted.close()


def test_immutable_writer_exception_still_blocks_dispatch(tmp_path, monkeypatch):
    @dataclass(frozen=True)
    class FrozenError(Exception):
        pass

    def fail(batch):
        raise FrozenError()

    journal = RecoveryJournal(tmp_path)
    monkeypatch.setattr(journal, "_write_completion_batch", fail)
    assert journal.begin("first", action="edit", payload={})["claimed"]
    journal.finish("first", True)
    journal.close()
    assert journal.status()["journal_unavailable_code"] == "completion_write_failed"
    assert journal.status()["writer_error_type"] == "FrozenError"
