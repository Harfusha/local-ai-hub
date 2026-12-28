import sqlite3
from contextlib import closing

import pytest

from local_ai_hub.telemetry import TelemetryStore


def test_legacy_http_rows_migrate_without_inventing_debug_links(tmp_path):
    store = TelemetryStore(tmp_path)
    store.record_http(request_id="req_abcdef123456", action="/api/search", status_code=200)
    assert store.flush()
    store.close()
    with closing(sqlite3.connect(store.path)) as con, con:
        con.execute("ALTER TABLE events DROP COLUMN debug_trace_id")

    reopened = TelemetryStore(tmp_path)
    try:
        rows = reopened.recent_http()
        assert len(rows) == 1
        assert rows[0]["request_id"] == "req_abcdef123456"
        assert rows[0]["debug_trace_id"] is None
        with closing(sqlite3.connect(reopened.path)) as con:
            assert con.execute("SELECT debug_trace_id FROM events").fetchone() == ("",)
    finally:
        reopened.close()


@pytest.mark.parametrize("value", ["a" * 32, "A" * 32, "a" * 31, "a" * 33, "req_abcdef123456", None])
def test_http_debug_link_requires_exact_lowercase_hex(tmp_path, value):
    store = TelemetryStore(tmp_path)
    try:
        store.record_http(request_id="req_abcdef123456", action="/api/search", debug_trace_id=value)
        store.record(event_type="stage", debug_trace_id="b" * 32)
        assert store.flush()
        row = store.recent_http()[0]
        assert row["request_id"] == "req_abcdef123456"
        assert row["debug_trace_id"] == (value if value == "a" * 32 else None)
        with closing(sqlite3.connect(store.path)) as con:
            assert con.execute("SELECT debug_trace_id FROM events WHERE event_type='stage'").fetchone() == ("",)
    finally:
        store.close()
