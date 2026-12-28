import sqlite3
import time
from contextlib import closing

from local_ai_hub.agent_diagnostics import project_status_response
from local_ai_hub.debug_traces import DebugTraceStore
from local_ai_hub.trace_references import filter_recent_http_trace_refs


def test_only_retained_captured_trace_ids_are_navigable(tmp_path):
    config = {"server": {"state_dir": str(tmp_path)}, "telemetry": {"mode": "full"}}
    store = DebugTraceStore(config)
    trace_id = store.start(kind="api_request", request_id="private-client-id")
    assert len(trace_id) == 32
    status = {"observability": {"recent_http": [
        {"debug_trace_id": trace_id, "request_id": "private-client-id"},
        {"debug_trace_id": "z" * 32, "request_id": "other-client-id"},
        {"request_id": "another-client-id"},
    ]}}
    filtered = filter_recent_http_trace_refs(status, store)
    rows = filtered["observability"]["recent_http"]
    assert rows[0]["debug_trace_id"] == trace_id
    assert rows[1]["debug_trace_id"] is None
    assert "debug_trace_id" not in rows[2]
    projected = project_status_response(filtered, enabled=False)
    shown = projected["observability"]["recent_http"]
    assert shown[0]["debug_trace_id"] == trace_id
    assert all("request_id" not in row for row in shown)
    assert status["observability"]["recent_http"][1]["debug_trace_id"] == "z" * 32

    with closing(sqlite3.connect(store.path)) as con:
        con.execute("UPDATE traces SET expires_at=? WHERE trace_id=?", (time.time() - 1, trace_id))
        con.commit()
    assert filter_recent_http_trace_refs(status, store)["observability"]["recent_http"][0]["debug_trace_id"] is None
    store.enabled = False
    assert not store.retained_ids({trace_id})


def test_stream_records_captured_id_separately_from_caller_identity(monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import http_server
    from local_ai_hub.http_api_stream import HttpStreamMixin

    events = []
    telemetry = SimpleNamespace(record_http=lambda **event: events.append(event))
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(telemetry=telemetry))
    handler = SimpleNamespace(
        path="/api/example", _request_path="/api/example", _agent=lambda: "test",
        _trace_request_id="caller-controlled", _trace_id="caller-controlled-trace",
        _debug_trace_id="a" * 32, _finish_debug_trace=lambda *_a, **_kw: None,
        _close_trace_context=lambda: None,
    )
    HttpStreamMixin._finish_stream_request(handler, True)
    assert len(events) == 1
    assert events[0]["request_id"] == "caller-controlled"
    assert events[0]["debug_trace_id"] == "a" * 32
    assert events[0]["trace_id"] == "caller-controlled-trace"
