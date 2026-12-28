import sqlite3
import threading
from contextlib import closing
from unittest.mock import Mock

import pytest

from local_ai_hub.telemetry import TelemetryStore
from tools.desktop import HubControl


def test_writer_acknowledges_commits_before_last_connection_checkpoint(tmp_path, monkeypatch):
    store = TelemetryStore(tmp_path, flush_interval_seconds=0.05)
    session = store.session_start()
    release = threading.Event()
    closed = threading.Event()
    connections = []
    real_connect = store._connect

    class SlowCheckpoint(sqlite3.Connection):
        def close(self):
            release.wait(5)
            super().close()
            closed.set()

    def connect():
        if threading.current_thread() is store._thread and not connections:
            con = sqlite3.connect(store.path, factory=SlowCheckpoint)
            connections.append(con)
            return con
        return real_connect()

    try:
        # Keep the periodic maintenance connection out of this writer test.
        monkeypatch.setattr(store, "_prune", lambda: None)
        monkeypatch.setattr(store, "session_heartbeat", lambda: None)
        monkeypatch.setattr(store, "_connect", connect)
        for action in ("first", "second"):
            store.record_http(action=action)
            page = store.tail_page(1)
            assert page["success"] and page["events"][0]["action"] == action
            assert store._writer_connection is connections[0]
            assert not closed.is_set()
        with closing(real_connect()) as db:
            assert db.execute(
                "SELECT last_heartbeat >= started_at FROM process_sessions WHERE id=?", (session,)
            ).fetchone()[0] == 1
    finally:
        release.set()
        store.close()
    assert closed.is_set() and store._writer_connection is None


@pytest.mark.parametrize(("state", "message"), [
    ("flush_incomplete", "not finished saving"),
    ("storage_unavailable", "storage is unavailable"),
    ("disabled", "recording is disabled"),
])
def test_audit_bridge_reports_the_specific_unavailable_state(monkeypatch, state, message):
    client = Mock()
    client._online.return_value = True
    client.get.return_value = {"success": False, "state": state, "events": []}
    control = HubControl()
    monkeypatch.setattr(control, "_client", lambda: client)
    with pytest.raises(RuntimeError, match=message):
        control.read("Audit")
    client.get.assert_called_once()
