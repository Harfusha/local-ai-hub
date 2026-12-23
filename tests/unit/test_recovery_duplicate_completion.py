import threading
from io import BytesIO
import json
from types import SimpleNamespace

import pytest

from local_ai_hub.resilience import RecoveryJournal
from local_ai_hub import http_server


@pytest.mark.parametrize("response", [None, {"ok": True, "count": 1}])
def test_duplicate_completion_never_poison_shared_journal(tmp_path, monkeypatch, response):
    journal = RecoveryJournal(tmp_path / "state")
    entered, release = threading.Event(), threading.Event()
    write = journal._write_completion_batch

    def blocked_write(batch):
        entered.set()
        assert release.wait(5)
        return write(batch)

    monkeypatch.setattr(journal, "_write_completion_batch", blocked_write)
    try:
        assert journal.begin("first", action="test", payload={})["claimed"]
        journal.finish("first", True, response=response)
        assert entered.wait(3)
        journal.finish("first", True, response=response)
        with pytest.raises(ValueError, match="conflicting"):
            journal.finish("first", False, "failed", status_code=500, response={"ok": False})
        release.set()
        with journal._changed:
            assert journal._changed.wait_for(lambda: not journal._writer_running, timeout=3)
        journal.finish("first", True, response=response)
        with pytest.raises(ValueError, match="conflicting"):
            journal.finish("first", False, "failed", status_code=500, response={"ok": False})
        assert journal.available
        assert journal.begin("second", action="test", payload={})["claimed"]
        journal.finish("second", True, response={"ok": True})
        with journal._changed:
            assert journal._changed.wait_for(lambda: not journal._writer_running, timeout=3)
        assert journal.available
        assert journal.begin("second", action="test", payload={})["response"] == {"ok": True}
    finally:
        release.set()
        journal.close()


def test_unowned_completion_is_not_enqueued(tmp_path):
    journal = RecoveryJournal(tmp_path / "state")
    try:
        with pytest.raises(ValueError, match="unowned"):
            journal.finish("unknown", True, response={"ok": True})
        assert journal.available
    finally:
        journal.close()


def test_http_does_not_send_conflicting_success(tmp_path, monkeypatch):
    journal = RecoveryJournal(tmp_path / "state")
    try:
        journal.begin("first", action="/api/mutate", payload={})
        journal.finish("first", True, response={"success": True, "value": "original"})
        with journal._changed:
            assert journal._changed.wait_for(lambda: not journal._writer_running, timeout=3)
        monkeypatch.setattr(http_server, "APP", SimpleNamespace(recovery=journal, config={}))
        handler = http_server.Handler.__new__(http_server.Handler)
        handler.headers = {}
        handler.path = "/api/mutate"
        handler._journal_request_id = "first"
        handler._journal_finished = False
        handler._debug_trace_finished = handler._telemetry_finished = True
        handler.wfile = BytesIO()
        handler._finish_debug_trace = lambda *a, **kw: None
        handler._close_trace_context = lambda: None
        handler._common_headers = lambda: None
        statuses = []
        handler.send_response = statuses.append
        handler.send_header = lambda *a: None
        handler.end_headers = lambda: None
        handler._send(200, {"success": True, "value": "other"}, raw_body=b"old response")
        body = json.loads(handler.wfile.getvalue())
        assert statuses == [409]
        assert body["outcome_unknown"] is True
        assert journal.available
    finally:
        journal.close()
