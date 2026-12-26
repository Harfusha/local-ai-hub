from local_ai_hub.telemetry import TelemetryStore
import sqlite3
from contextlib import closing


def test_provider_cache_unknown_zero_and_positive_are_distinct(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True, flush_interval_seconds=0.01)
    try:
        for action, value in (("unknown", None), ("zero", 0), ("positive", 12)):
            store.record(event_type="inference", action=action, cache_read_tokens=value)
        assert store.flush()
        assert [row["cache_read_tokens"] for row in store.tail(3)] == [12, 0, None]
        usage = {row["action"]: row["cache_read_tokens"]
                 for row in store.report(scope="process")["provider_token_usage"]}
        assert usage == {"unknown": None, "zero": 0, "positive": 12}
        assert store.summary(scope="process")["provider_cache_read_samples"] == 2
    finally:
        store.close()


def test_legacy_cache_zero_is_not_backfilled_as_measured(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True, flush_interval_seconds=0.01)
    for value in (0, 7):
        store.record(event_type="inference", action="legacy", cache_read_tokens=value)
    assert store.flush()
    path = store.path
    store.close()
    # Simulate the previous schema in this isolated test database.
    with closing(sqlite3.connect(path)) as con:
        con.execute("ALTER TABLE events DROP COLUMN cache_read_tokens_measured")
        con.commit()
    reopened = TelemetryStore(tmp_path, enabled=True, flush_interval_seconds=0.01)
    try:
        assert [row["cache_read_tokens"] for row in reopened.tail(2)] == [7, None]
    finally:
        reopened.close()
