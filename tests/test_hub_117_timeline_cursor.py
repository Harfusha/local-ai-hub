import sqlite3
import time
from contextlib import closing
from pathlib import Path

from local_ai_hub.telemetry import TelemetryStore


def test_timeline_cursor_survives_timestamp_ties_and_new_event(tmp_path: Path) -> None:
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.05)
    try:
        for index in range(5):
            store.record_http(action=f"operation_{index}", success=True)
        assert store.flush(10)

        # Force an exact tie independent of the platform clock resolution.
        timestamp = time.time()
        with closing(sqlite3.connect(store.path)) as db, db:
            db.execute("UPDATE events SET created_at = ?", (timestamp,))
            ids = [row[0] for row in db.execute("SELECT id FROM events ORDER BY id")]
        assert len(ids) == 5

        recent = store.get_timeline_page(limit=2)
        assert [row["id"] for row in recent["timeline"]] == ids[3:]
        assert [row["timestamp"] for row in recent["timeline"]] == [timestamp, timestamp]
        assert recent["has_more"] and recent["next_cursor"] == ids[3]

        store.record_http(action="new_arrival", success=True)
        assert store.flush(10)
        older = store.get_timeline_page(limit=2, before_id=recent["next_cursor"])
        assert [row["id"] for row in older["timeline"]] == ids[1:3]
        assert older["has_more"] and older["next_cursor"] == ids[1]
        oldest = store.get_timeline_page(limit=2, before_id=older["next_cursor"])
        assert [row["id"] for row in oldest["timeline"]] == ids[:1]
        assert not oldest["has_more"] and oldest["next_cursor"] is None

        refreshed = store.get_timeline_page(limit=2)
        assert [row["action"] for row in refreshed["timeline"]] == ["operation_4", "new_arrival"]
    finally:
        store.close()
