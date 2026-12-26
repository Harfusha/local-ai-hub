import sqlite3
import time
from contextlib import closing

from local_ai_hub.artifacts import ArtifactStore


def test_read_lock_wait_does_not_exceed_short_phase_budget(tmp_path):
    store = ArtifactStore(tmp_path)
    with closing(sqlite3.connect(":memory:")) as connection:
        store._configure_read_deadline(connection, time.monotonic() + 0.25)
        busy_ms = connection.execute("PRAGMA busy_timeout").fetchone()[0]
        assert 1 <= busy_ms <= 250
