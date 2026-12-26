import sqlite3
from contextlib import closing

from local_ai_hub.change_commit_journal import (
    CommitJournal, migrate_commit_journal_for_update, verify_commit_journal_for_update,
)


def test_commit_journal_read_and_migration_with_uri_characters(tmp_path):
    state = tmp_path / "state # 100%"
    journal = CommitJournal(state)
    assert verify_commit_journal_for_update(journal.path)
    assert CommitJournal(state).path == journal.path
    assert list(tmp_path.iterdir()) == [state]
    migrate_commit_journal_for_update(journal.path)
    with closing(sqlite3.connect(journal.path)) as db:
        db.execute("ALTER TABLE git_tree_checks_v1 DROP COLUMN attempt")
        db.commit()
    assert not verify_commit_journal_for_update(journal.path)
    migrate_commit_journal_for_update(journal.path)
    assert verify_commit_journal_for_update(journal.path)
    assert CommitJournal(state).path == journal.path
