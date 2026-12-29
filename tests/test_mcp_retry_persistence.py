import sqlite3
from contextlib import closing

from local_ai_hub.telemetry import TelemetryStore


def test_tool_accounting_persists_measured_and_unknown_retries(tmp_path):
    store = TelemetryStore(tmp_path)
    try:
        assert store.record_tool_accounting({"tool": "local_ai_repo", "operation": "search", "retry_count": 2})
        assert store.record_tool_accounting({"tool": "local_ai_repo", "operation": "search"})
        assert store.flush()
        with closing(sqlite3.connect(store.path)) as connection:
            rows = connection.execute(
                "SELECT retry_count, retry_count_measured FROM events "
                "WHERE event_type='tool_accounting' ORDER BY id"
            ).fetchall()
        assert rows == [(2, 1), (0, 0)]
    finally:
        store.close()
