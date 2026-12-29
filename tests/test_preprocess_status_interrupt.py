import sqlite3

import pytest

from local_ai_hub.preprocess_status import fetch_file_and_external_counts


def test_status_count_propagates_sqlite_interrupt_without_retry():
    class InterruptedConnection:
        calls = 0

        def execute(self, *_args):
            self.calls += 1
            error = sqlite3.OperationalError("interrupted")
            error.sqlite_errorcode = sqlite3.SQLITE_INTERRUPT
            raise error

    connection = InterruptedConnection()
    with pytest.raises(sqlite3.OperationalError, match="interrupted"):
        fetch_file_and_external_counts(
            connection, ["project"], False, "", "", 100,
            inventory_observations={},
        )
    assert connection.calls == 1
