import sqlite3
from contextlib import closing

from local_ai_hub.resilience import RecoveryJournal


def test_status_missing_schema_is_unavailable_without_repair(tmp_path):
    journal = RecoveryJournal(tmp_path)
    with closing(sqlite3.connect(journal.path)) as con, con:
        con.execute("DROP TABLE requests")
    before = journal.path.read_bytes()
    status = journal.status()
    assert status["journal_available"] is False
    assert status["status_available"] is False
    assert status["counts"] == {}
    assert status["recent"] == []
    assert journal.path.read_bytes() == before
    assert not journal._journal_unavailable_marker.exists()


def test_status_busy_does_not_permanently_disable_journal(tmp_path, monkeypatch):
    from local_ai_hub import resilience

    journal = RecoveryJournal(tmp_path)

    def busy(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(resilience, "connect_sqlite", busy)
    status = journal.status()
    assert status["status_available"] is False
    assert status["journal_available"] is True
    assert journal.available
