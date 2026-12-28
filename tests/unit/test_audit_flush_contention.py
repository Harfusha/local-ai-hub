import sqlite3
import threading

from local_ai_hub.telemetry import TelemetryStore


def test_audit_tail_survives_a_single_transient_writer_lock(tmp_path, monkeypatch):
    store = TelemetryStore(tmp_path, flush_interval_seconds=0.5)
    persist = store._flush_batch
    attempts = 0

    def transient_busy(batch):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise sqlite3.OperationalError("database is locked")
        persist(batch)

    try:
        monkeypatch.setattr(store, "_flush_batch", transient_busy)
        store.record_http(action="audit_probe")
        page = store.tail_page(1)
        assert page["state"] == "available"
        assert [row["action"] for row in page["events"]] == ["audit_probe"]
        assert attempts == 2
        assert store.flush_status(0)["written"] == 1
    finally:
        store.close()


def test_audit_does_not_substitute_a_stale_page_while_commit_is_blocked(tmp_path, monkeypatch):
    store = TelemetryStore(tmp_path)
    persist = store._flush_batch
    release = threading.Event()

    def blocked(batch):
        release.wait(5)
        persist(batch)

    try:
        store.record_http(action="old")
        assert store.flush(2)
        monkeypatch.setattr(store, "_flush_batch", blocked)
        store.record_http(action="new")
        page = store.tail_page(1)
        assert not page["success"]
        assert page["state"] == "flush_incomplete"
        assert page["events"] == []
        release.set()
        assert store.flush(2)
        assert store.tail_page(1)["events"][0]["action"] == "new"
    finally:
        release.set()
        store.close()
