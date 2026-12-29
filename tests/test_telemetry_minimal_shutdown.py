import sqlite3
from contextlib import closing

from local_ai_hub.telemetry import TelemetryStore


def test_minimal_snapshot_and_laya_do_not_leave_pending_records(tmp_path):
    store = TelemetryStore(tmp_path, mode="minimal")
    try:
        assert store.record_snapshot("test", {"count": 1}) is False
        assert store.record_laya_eligibility(
            decision_id="decision-1", mode="advisory", category="context_source"
        ) is False
        assert store._queue.empty()
        assert store._writer_snapshot()["pending"] == 0
        assert store.close() is True
    finally:
        store.close()


def test_full_mode_snapshot_is_persisted_before_close(tmp_path):
    store = TelemetryStore(tmp_path, mode="full", flush_interval_seconds=0.05)
    try:
        assert store.record_snapshot("test", {"count": 1}) is True
        assert store.close() is True
        assert store._writer_snapshot()["pending"] == 0
        with closing(sqlite3.connect(store.path)) as connection:
            assert connection.execute(
                "SELECT metrics_json FROM snapshots WHERE name = ?", ("test",)
            ).fetchone() == ('{"count":1}',)
    finally:
        store.close()
