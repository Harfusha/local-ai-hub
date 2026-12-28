import sqlite3

from local_ai_hub.telemetry import TelemetryStore


def test_failed_reset_preserves_live_state(tmp_path, monkeypatch):
    store = TelemetryStore(tmp_path)
    try:
        store.record_http(action="/api/status", status_code=200)
        assert store.flush()
        stats = dict(store._stats)
        live = list(store._live_events)
        started = store.process_started_at

        def unavailable():
            raise sqlite3.OperationalError("database temporarily unavailable")

        monkeypatch.setattr(store, "_connect", unavailable)
        assert store.reset() is False
        assert store._stats == stats
        assert list(store._live_events) == live
        assert store.process_started_at == started
    finally:
        store.close()


def test_failed_delete_rolls_back_persisted_and_live_state(tmp_path):
    from contextlib import closing

    store = TelemetryStore(tmp_path)
    try:
        store.record_http(action="/api/status", status_code=200)
        assert store.flush()
        stats = dict(store._stats)
        live = list(store._live_events)
        with closing(sqlite3.connect(store.path)) as con, con:
            assert con.execute("SELECT COUNT(*) FROM daily_rollups").fetchone()[0] == 1
            con.execute("""CREATE TRIGGER reject_rollup_delete BEFORE DELETE ON daily_rollups
                           BEGIN SELECT RAISE(ABORT, 'injected reset failure'); END""")

        assert store.reset() is False
        assert store._stats == stats
        assert list(store._live_events) == live
        with closing(sqlite3.connect(store.path)) as con:
            assert con.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
            assert con.execute("SELECT COUNT(*) FROM daily_rollups").fetchone()[0] == 1
    finally:
        store.close()
