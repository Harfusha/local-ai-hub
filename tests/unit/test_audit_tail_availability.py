import sqlite3

from local_ai_hub.telemetry import TelemetryStore


def test_audit_tail_distinguishes_empty_disabled_and_bounded(tmp_path):
    disabled = TelemetryStore(tmp_path / "disabled", enabled=False)
    try:
        assert disabled.tail_page()["state"] == "disabled"
        assert disabled.tail_page()["has_more"] is None
    finally:
        disabled.close()
    store = TelemetryStore(tmp_path / "enabled", enabled=True)
    try:
        empty = store.tail_page(1)
        assert empty["success"] and empty["events"] == [] and empty["has_more"] is False
        store.record(event_type="http", action="first")
        store.record(event_type="http", action="second")
        page = store.tail_page(1)
        assert page["success"] and page["has_more"] is True
        assert len(page["events"]) == 1 and page["events"][0]["action"] == "second"
    finally:
        store.close()


def test_audit_tail_reports_incomplete_flush_and_storage_failure(tmp_path, monkeypatch):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(store, "flush", lambda *_: False)
            assert store.tail_page()["state"] == "flush_incomplete"
            timeline = store.get_timeline_page()
            assert timeline["state"] == "flush_incomplete"
            assert timeline["snapshot_complete"] is False
        with monkeypatch.context() as patch:
            def unavailable():
                raise sqlite3.OperationalError("unavailable")
            patch.setattr(store, "_connect", unavailable)
            page = store.tail_page()
            assert not page["success"] and page["state"] == "storage_unavailable"
            assert page["has_more"] is None
    finally:
        store.close()
