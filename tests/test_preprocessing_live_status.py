import sqlite3
import time
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub import preprocess_status


def test_status_cache_lifetime_starts_after_snapshot_is_built(monkeypatch, tmp_path):
    database = tmp_path / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("CREATE TABLE projects (root TEXT, updated_at REAL)")

    def connect():
        con = sqlite3.connect(database)
        con.row_factory = sqlite3.Row
        return con

    clock = [10.0]
    calls = []
    original = preprocess_status.fetch_file_and_external_counts

    def slow_counts(*args, **kwargs):
        calls.append(True)
        clock[0] += 5.0
        return original(*args, **kwargs)

    monkeypatch.setattr(preprocess_status, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time))
    monkeypatch.setattr(preprocess_status, "fetch_file_and_external_counts", slow_counts)
    preprocessor = SimpleNamespace(_connect=connect)
    first = preprocess_status.derive_preprocess_status(preprocessor)
    second = preprocess_status.derive_preprocess_status(preprocessor)
    assert first == second
    assert len(calls) == 1
