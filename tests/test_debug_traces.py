from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing, contextmanager
from types import SimpleNamespace

import pytest

from local_ai_hub import debug_traces, http_server
from local_ai_hub import trace_context
from local_ai_hub.debug_traces import DebugTraceStore, redact_trace_export


def _config(tmp_path, **overrides):
    values = {
        "enabled": True,
        "terminal_ttl_seconds": 10,
        "max_bytes": 32 * 1024 * 1024,
        "max_sessions": 100,
        "max_events_per_session": 20,
        "max_event_bytes": 2048,
        "max_session_text_bytes": 32 * 1024,
        "cleanup_batch_size": 1,
        "max_list_limit": 100,
    }
    values.update(overrides)
    values["mode"] = "full" if values.pop("enabled") else "minimal"
    return {"server": {"state_dir": str(tmp_path)}, "telemetry": values}


def test_trace_list_defaults_to_200_and_accepts_higher_configured_limit(tmp_path):
    default_config = _config(tmp_path / "default")
    del default_config["telemetry"]["max_list_limit"]
    assert DebugTraceStore(default_config).max_list_limit == 200


def test_trace_default_session_capacity_covers_multiday_retention_window(tmp_path):
    config = _config(tmp_path / "default")
    del config["telemetry"]["max_sessions"]

    assert DebugTraceStore(config).max_sessions == 6000


def test_trace_purge_transaction_timeout_is_retryable(monkeypatch, tmp_path):
    store = DebugTraceStore(_config(tmp_path))

    @contextmanager
    def timeout_transaction(connection, **_kwargs):
        yield connection
        raise TimeoutError("write budget elapsed")

    monkeypatch.setattr(debug_traces, "write_transaction", timeout_transaction)

    assert store.purge() == {
        "success": False,
        "error": "trace purge exceeded its transaction budget",
        "retryable": True,
    }


def test_trace_cleanup_checks_file_size_outside_write_transaction(monkeypatch, tmp_path):
    store = DebugTraceStore(_config(tmp_path))
    assert store.start(kind="request")
    transaction_active = False
    write_transaction = debug_traces.write_transaction
    file_bytes = store._file_bytes

    @contextmanager
    def observe_transaction(connection, **kwargs):
        nonlocal transaction_active
        with write_transaction(connection, **kwargs):
            transaction_active = True
            try:
                yield connection
            finally:
                transaction_active = False

    def observe_file_size():
        assert transaction_active is False
        return file_bytes()

    monkeypatch.setattr(debug_traces, "write_transaction", observe_transaction)
    monkeypatch.setattr(store, "_file_bytes", observe_file_size)

    result = store.cleanup(now=time.time())

    assert result["deleted_sessions"] == 0
    assert result["busy"] is False
    assert DebugTraceStore(_config(tmp_path / "custom", max_list_limit=500)).max_list_limit == 500


def test_trace_export_redacts_credentials_without_mutating_local_trace(tmp_path):
    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="api_request", action="/api/reason")
    store.event(trace_id, "request", {
        "api_token": "secret-value",
        "authorization": "Bearer secret-value",
        "path": r"C:\private\project\prompt.txt",
    })
    detail = store.detail(trace_id, since_seq=0, full_payload=True)

    exported = redact_trace_export(detail)

    assert exported["events"][0]["payload"] == {
        "api_token": "[redacted]",
        "authorization": "Bearer [redacted]",
        "path": "[path]",
    }
    assert detail["events"][0]["payload"]["api_token"] == "secret-value"


def test_trace_store_purge_removes_all_sessions_and_events(tmp_path):
    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="api_request", action="/api/reason")
    store.event(trace_id, "request", {"prompt": "private"})

    result = store.purge()

    assert result == {"success": True, "deleted_sessions": 1, "deleted_events": 1}
    assert store.stats()["counts"] == {}
    assert store.stats()["events"] == 0


def test_debug_trace_export_http_is_bounded_and_redacted(tmp_path, monkeypatch):
    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="api_request", action="/api/reason")
    store.event(trace_id, "request", {"api_token": "secret-value", "path": r"C:\private\prompt.txt"})
    app = SimpleNamespace(
        config={"telemetry": {"mode": "full"}},
        debug_traces=store,
        async_jobs=SimpleNamespace(path=tmp_path / "jobs.sqlite3"),
    )
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(http_server, "_operational_mode_api", lambda: SimpleNamespace(
        load_operational_mode=lambda **_kwargs: SimpleNamespace(mode="active", degraded=False),
        operational_mode_gate_error=lambda *_args, **_kwargs: None,
    ))
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = f"/api/debug-traces/{trace_id}/export?limit=999999"
    handler.command = "GET"
    handler.client_address = ("127.0.0.1", 12345)
    handler.headers = {}
    handler._authorization_succeeded = True
    handler._require_authorized = lambda: True
    handler._authorize_admin_action = lambda action: action == "debug_traces.export"
    handler._audit_admin_action = lambda *_args, **_kwargs: True
    handler._begin_trace = lambda _path: None
    handler.responses = []
    handler._send = lambda status, data: handler.responses.append((status, data))

    handler.do_GET()

    status, exported = handler.responses[0]
    assert status == 200
    assert exported["redacted_export"] is True
    assert exported["limit"] == 1000
    assert exported["events"][0]["payload"] == {"api_token": "[redacted]", "path": "[path]"}


def test_debug_trace_export_rejects_path_traversal(tmp_path, monkeypatch):
    store = DebugTraceStore(_config(tmp_path))
    app = SimpleNamespace(
        config={"telemetry": {"mode": "full"}},
        debug_traces=store,
        async_jobs=SimpleNamespace(path=tmp_path / "jobs.sqlite3"),
    )
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args, **_kwargs: None)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/debug-traces/../../private/export"
    handler.command = "GET"
    handler.client_address = ("127.0.0.1", 12345)
    handler.headers = {}
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda _path: None
    handler.responses = []
    handler._send = lambda status, data: handler.responses.append((status, data))

    handler.do_GET()

    assert handler.responses == [(404, {"success": False, "error": "trace not found"})]


@pytest.mark.parametrize(
    ("detail_result", "expected_status"),
    [
        ({"error": "trace not found"}, 404),
        ({"success": False, "error_code": "trace_detail_oversize"}, 413),
        ({"success": False, "retryable": True}, 503),
        ({"success": False, "retryable": False}, 500),
    ],
)
def test_debug_trace_export_maps_detail_failures_to_http_status(
    monkeypatch, tmp_path, detail_result, expected_status
):
    app = SimpleNamespace(
        config={"telemetry": {"mode": "full"}},
        debug_traces=SimpleNamespace(enabled=True, detail=lambda *_args, **_kwargs: dict(detail_result)),
        async_jobs=SimpleNamespace(path=tmp_path / "jobs.sqlite3"),
    )
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(http_server, "_operational_mode_api", lambda: SimpleNamespace(
        load_operational_mode=lambda **_kwargs: SimpleNamespace(mode="active", degraded=False),
        operational_mode_gate_error=lambda *_args, **_kwargs: None,
    ))
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/debug-traces/trace-1/export"
    handler.command = "GET"
    handler.client_address = ("127.0.0.1", 12345)
    handler.headers = {}
    handler._authorization_succeeded = True
    handler._require_authorized = lambda: True
    handler._authorize_admin_action = lambda action: action == "debug_traces.export"
    handler._audit_admin_action = lambda *_args, **_kwargs: True
    handler._begin_trace = lambda _path: None
    handler.responses = []
    handler._send = lambda status, data: handler.responses.append((status, data))

    handler.do_GET()

    assert handler.responses[0][0] == expected_status
    assert handler.responses[0][1] == detail_result


def test_debug_trace_purge_http_requires_explicit_confirm_and_admin(tmp_path, monkeypatch):
    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="api_request")
    store.event(trace_id, "request", {"prompt": "private"})
    app = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}}, debug_traces=store, recovery=None)
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args, **_kwargs: None)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/debug-traces/purge"
    handler.command = "POST"
    handler.headers = {}
    handler._authorization_succeeded = True
    handler._require_authorized = lambda: True
    handler._authorize_admin_action = lambda action: action == "debug_traces.purge"
    handler._audit_admin_action = lambda *_args, **_kwargs: True
    handler._begin_trace = lambda _path: None
    handler._read_json = lambda: {"confirm": True}
    handler.responses = []
    handler._send = lambda status, data: handler.responses.append((status, data))

    handler.do_POST()

    assert handler.responses == [(200, {"success": True, "deleted_sessions": 1, "deleted_events": 1})]


@pytest.mark.parametrize("payload", [{}, {"confirm": False}, {"confirm": True, "extra": 1}])
def test_debug_trace_purge_http_rejects_noncanonical_confirmation(tmp_path, monkeypatch, payload):
    app = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}}, debug_traces=SimpleNamespace(
        purge=lambda: pytest.fail("purge must not run without exact confirm=true")
    ), recovery=None)
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args, **_kwargs: None)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/debug-traces/purge"
    handler.command = "POST"
    handler.headers = {}
    handler._authorization_succeeded = True
    handler._require_authorized = lambda: True
    handler._authorize_admin_action = lambda action: action == "debug_traces.purge"
    handler._audit_admin_action = lambda *_args, **_kwargs: True
    handler._begin_trace = lambda _path: None
    handler._read_json = lambda: payload
    handler.responses = []
    handler._send = lambda status, data: handler.responses.append((status, data))

    handler.do_POST()

    assert handler.responses == [(
        400,
        {"success": False, "error": "explicit confirm=true is required", "terminal": True, "retryable": False},
    )]


def test_detailed_traces_default_to_off_without_explicit_opt_in(tmp_path):
    store = DebugTraceStore({"server": {"state_dir": str(tmp_path)}})
    assert store.enabled is False
    assert store.start(kind="api_request", action="/api/test") == ""


def test_trace_start_rejects_retired_tenant_argument(tmp_path):
    store = DebugTraceStore(_config(tmp_path))
    with pytest.raises(TypeError):
        store.start(kind="api_request", tenant=None)


def test_trace_context_tracks_request_trace_and_agent_only():
    from local_ai_hub import trace_context

    assert not hasattr(trace_context, "current_tenant")
    tokens = trace_context.set_context(request_id="request-1", trace_id="trace-1", agent="agent-1")
    try:
        assert len(tokens) == 3
    finally:
        trace_context.reset_context(tokens)


def test_initial_trace_event_commits_with_session_and_retains_complete_payload(tmp_path, monkeypatch):
    store = DebugTraceStore(_config(tmp_path, max_event_bytes=8192))
    connect = store._connect
    connections = []

    def counted_connect():
        connection = connect()
        connections.append(connection)
        return connection

    monkeypatch.setattr(store, "_connect", counted_connect)
    payload = {"method": "POST", "path": "/" + "x" * 5000, "request_id": "request-1"}
    trace_id = store.start(kind="api_request", initial_event=("request_received", payload))
    assert trace_id
    assert len(connections) == 1
    detail = store.detail(trace_id, full_payload=True)
    assert detail["events"][0]["event_type"] == "request_received"
    assert detail["events"][0]["payload"] == payload


def test_initial_trace_event_failure_does_not_leave_partial_session(tmp_path, monkeypatch):
    store = DebugTraceStore(_config(tmp_path))

    def failed_event(*_args):
        raise sqlite3.OperationalError("injected event write failure")

    monkeypatch.setattr(store, "_append_event", failed_event)
    assert store.start(kind="api_request", initial_event=("request_received", {})) == ""
    with closing(store._connect()) as connection:
        assert connection.execute("SELECT COUNT(*) FROM traces").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM trace_events").fetchone()[0] == 0


def test_http_trace_start_uses_one_transaction_for_initial_event(tmp_path, monkeypatch):
    store = DebugTraceStore(_config(tmp_path))
    connect = store._connect
    connections = []

    def counted_connect():
        connection = connect()
        connections.append(connection)
        return connection

    monkeypatch.setattr(store, "_connect", counted_connect)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        config={}, debug_traces=store,
        telemetry=SimpleNamespace(record_live=lambda **_kwargs: None),
    ))
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.headers = {}
    handler.command = "POST"
    handler._agent = lambda: "agent"
    try:
        handler._begin_trace("/api/security_audit")
        assert handler._debug_trace_id
        assert len(connections) == 1
        debug_observer = trace_context.observer()
        assert debug_observer is not None
        debug_observer.output_delta("captured model answer")
    finally:
        handler._close_trace_context()
    detail = store.detail(handler._debug_trace_id, full_payload=True)
    assert detail["events"][0]["payload"]["method"] == "POST"
    assert detail["events"][0]["payload"]["path"] == "/api/security_audit"
    assert detail["session"]["output"] == "captured model answer"
    assert any(event["event_type"] == "output_delta" for event in detail["events"])


def test_trace_defaults_allow_large_retained_payloads(tmp_path):
    config = _config(tmp_path)
    del config["telemetry"]["max_event_bytes"]
    del config["telemetry"]["max_session_text_bytes"]

    store = DebugTraceStore(config)

    assert store.max_event_bytes == 8 * 1024 * 1024
    assert store.max_session_text_bytes == 64 * 1024 * 1024



def test_trace_retention_days_override_terminal_ttl_and_are_reported(tmp_path):
    store = DebugTraceStore(_config(tmp_path, terminal_ttl_seconds=10, retention_days=2))
    trace_id = store.start(kind="api_request")
    store.finish(trace_id, state="done", response={"ok": True})

    with closing(sqlite3.connect(store.path)) as con:
        updated_at, expires_at = con.execute(
            "SELECT updated_at,expires_at FROM traces WHERE trace_id=?", (trace_id,)
        ).fetchone()

    assert expires_at - updated_at >= 2 * 86400 - 1
    assert store.stats()["retention_days"] == 2


def test_trace_detail_preserves_ordered_full_debug_content(tmp_path):
    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="async_job", agent="codex", action="reason")

    store.event(trace_id, "model_request", {"prompt": "full prompt", "system": "full system"})
    store.event(trace_id, "output_delta", {"text": "part"})
    store.update(trace_id, output="part")
    store.finish(trace_id, state="done", response={"text": "part"})

    detail = store.detail(trace_id, since_seq=0)
    assert detail["session"]["state"] == "done"
    assert detail["session"]["response"] == {"text": "part"}
    assert detail["session"]["output"] == "part"
    assert [event["event_type"] for event in detail["events"]] == ["model_request", "output_delta", "done"]
    assert detail["events"][0]["payload"]["prompt"] == "full prompt"


def test_trace_detail_since_seq_and_list_filters_are_bounded(tmp_path):
    store = DebugTraceStore(_config(tmp_path))
    first = store.start(kind="api_request", agent="codex", action="/api/reason", model="m1")
    store.event(first, "request_received", {"body": {"task": "inspect"}})
    second = store.start(kind="async_job", agent="worker", action="reason", model="m2")

    detail = store.detail(first, since_seq=0)
    assert [event["event_type"] for event in detail["events"]] == ["request_received"]
    listed = store.list(kind="async_job", agent="worker", limit=1, offset=0)
    assert listed["total"] == 1
    assert listed["items"][0]["trace_id"] == second


def test_trace_list_filters_exact_request_id(tmp_path):
    store = DebugTraceStore(_config(tmp_path))
    matching = store.start(kind="api_request", action="/api/reason")
    other = store.start(kind="api_request", action="/api/complete")
    store.link(matching, request_id="req-match")
    store.link(other, request_id="req-other")

    listed = store.list(request_id="req-match")

    assert listed["total"] == 1
    assert [item["trace_id"] for item in listed["items"]] == [matching]
    assert listed["items"][0]["request_id"] == "req-match"


def test_trace_detail_pages_in_sequence_order_with_stable_cursor(tmp_path):
    from local_ai_hub.json_utils import dumps as json_dumps

    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="api_request", agent="codex", action="/api/reason")
    for index in range(5):
        store.event(trace_id, "output_delta", {"index": index})

    first = store.detail(trace_id, since_seq=0, limit=2)
    second = store.detail(trace_id, since_seq=first["next_seq"], limit=2)
    third = store.detail(trace_id, since_seq=second["next_seq"], limit=2)

    assert [event["seq"] for event in first["events"]] == [1, 2]
    assert [event["seq"] for event in second["events"]] == [3, 4]
    assert [event["seq"] for event in third["events"]] == [5]
    assert first["has_more"] is True
    assert second["has_more"] is True
    assert third["has_more"] is False
    assert [first["next_seq"], second["next_seq"], third["next_seq"]] == [2, 4, 5]
    assert first["events_total"] == 5
    assert first["response_bytes"] == len(json_dumps(first).encode("utf-8"))
    past_end = store.detail(trace_id, since_seq=999, limit=2)
    assert past_end["cursor_reset"] is False
    assert past_end["events"] == []


def test_trace_detail_byte_budget_pages_at_event_boundaries(tmp_path):
    from local_ai_hub.json_utils import dumps as json_dumps

    store = DebugTraceStore(_config(tmp_path, max_event_bytes=8192))
    trace_id = store.start(kind="api_request", agent="codex", action="/api/reason")
    for index in range(8):
        store.event(trace_id, "output_delta", {"index": index, "text": "x" * 1500})

    page = store.detail(trace_id, since_seq=0, limit=100, max_bytes=5000)

    assert page["success"] is True
    assert 1 <= len(page["events"]) < 8
    assert page["page_truncated"] is True
    assert page["has_more"] is True
    assert page["next_seq"] == page["events"][-1]["seq"]
    assert page["response_bytes"] <= 5000
    assert page["response_bytes"] == len(json_dumps(page).encode("utf-8"))


def test_trace_detail_required_bytes_follow_first_trimmed_event(tmp_path):
    from local_ai_hub.json_utils import dumps as json_dumps

    store = DebugTraceStore(_config(tmp_path, max_event_bytes=8192))
    trace_id = store.start(kind="api_request", agent="codex", action="/api/reason")
    store.event(trace_id, "output_delta", {"text": "a" * 800})
    store.event(trace_id, "output_delta", {"text": "b" * 800})
    store.event(trace_id, "output_delta", {"text": "c" * 5000})

    first_event_page = store.detail(trace_id, limit=1, max_bytes=64 * 1024)
    page_budget = first_event_page["response_bytes"] + 16
    page = store.detail(trace_id, limit=100, max_bytes=page_budget)
    full = store.detail(trace_id, limit=100, max_bytes=64 * 1024)

    assert page["success"] is True
    assert page["page_truncated"] is True
    assert [event["seq"] for event in page["events"]] == [1]
    assert page["next_seq"] == 1
    assert page["oversize_seq"] == 2
    next_event = next(event for event in full["events"] if event["seq"] == page["oversize_seq"])
    candidate = dict(page)
    candidate["events"] = [*page["events"], next_event]
    candidate["next_seq"] = next_event["seq"]
    candidate["has_more"] = candidate["next_seq"] < page["last_seq"]
    candidate["page_truncated"] = False
    candidate["oversize_seq"] = None
    candidate["required_bytes"] = None
    candidate["response_bytes"] = 0
    for _ in range(5):
        required_bytes = len(json_dumps(candidate).encode("utf-8"))
        if candidate["response_bytes"] == required_bytes:
            break
        candidate["response_bytes"] = required_bytes

    assert page["required_bytes"] == required_bytes
    assert page["response_bytes"] <= page_budget


def test_trace_detail_reports_oversize_event_without_advancing_cursor(tmp_path):
    store = DebugTraceStore(_config(tmp_path, max_event_bytes=8192))
    trace_id = store.start(kind="api_request", agent="codex", action="/api/reason")
    store.event(trace_id, "output_delta", {"text": "full-payload-" + "x" * 6000})

    blocked = store.detail(trace_id, since_seq=0, limit=10, max_bytes=4096)
    recovered = store.detail(trace_id, since_seq=0, limit=10, max_bytes=16 * 1024)

    assert blocked["success"] is False
    assert blocked["error_code"] == "trace_detail_oversize"
    assert blocked["next_seq"] == 0
    assert blocked["oversize_seq"] == 1
    assert blocked["required_bytes"] > blocked["max_bytes"]
    assert blocked["response_bytes"] <= blocked["max_bytes"]
    assert recovered["success"] is True
    assert recovered["events"][0]["payload"]["text"] == "full-payload-" + "x" * 6000
    assert recovered["response_bytes"] <= recovered["max_bytes"]
def test_trace_list_skips_empty_project_before_root_fallback(tmp_path):
    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="api_request", action="/api/reason")
    store.update(trace_id, request={"project": "", "root": r"C:\projects\alpha"})

    listed = store.list()

    assert listed["items"][0]["project"] == "alpha"


def test_trace_list_keeps_project_label_when_request_preview_is_truncated(tmp_path):
    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="api_request", action="/api/reason")
    store.update(
        trace_id,
        request={"root": r"C:\work\project-alpha", "prompt": "x" * (store.CONTENT_PREVIEW_CHARS + 100)},
    )

    listed = store.list()

    assert listed["items"][0]["project"] == "project-alpha"


@pytest.mark.parametrize("offset", [2**63 - 1, 2**63, 2**100])
def test_trace_list_accepts_offsets_beyond_sqlite_integer_range(tmp_path, offset):
    store = DebugTraceStore(_config(tmp_path))
    store.start(kind="async_job", action="reason")

    listed = store.list(offset=offset)

    assert listed["success"] is True
    assert listed["total"] == 1
    assert listed["offset"] == offset
    assert listed["items"] == []


def test_debug_trace_list_route_handles_sqlite_oversized_offset(tmp_path, monkeypatch):
    offset = 2**100
    store = DebugTraceStore(_config(tmp_path))
    store.start(kind="async_job", action="reason")
    app = type("App", (), {"debug_traces": store})()
    monkeypatch.setattr(http_server, "APP", app)

    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = f"/api/debug-traces?offset={offset}"
    handler.headers = {}
    handler.command = "GET"
    handler._begin_trace = lambda path: None
    handler._require_authorized = lambda: True
    handler._authorization_succeeded = True
    handler._authorize_admin_action = lambda action: action == "debug_traces.list"
    handler._reconcile_debug_trace = lambda item: None
    responses = []
    handler._send = lambda status, data: responses.append((status, data))

    handler.do_GET()

    assert responses == [(
        200,
        {"success": True, "items": [], "total": 1, "limit": 50, "offset": offset},
    )]


def test_debug_trace_list_route_filters_request_id(tmp_path, monkeypatch):
    store = DebugTraceStore(_config(tmp_path))
    matching = store.start(kind="api_request", action="/api/reason")
    other = store.start(kind="api_request", action="/api/complete")
    store.link(matching, request_id="req-match")
    store.link(other, request_id="req-other")
    app = type("App", (), {"debug_traces": store, "config": {"telemetry": {"mode": "full"}}})()
    monkeypatch.setattr(http_server, "APP", app)

    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/debug-traces?request_id=req-match"
    handler.headers = {}
    handler.command = "GET"
    handler._begin_trace = lambda path: None
    handler._require_authorized = lambda: True
    handler._authorization_succeeded = True
    handler._authorize_admin_action = lambda action: action == "debug_traces.list"
    handler._reconcile_debug_trace = lambda item: None
    responses = []
    handler._send = lambda status, data: responses.append((status, data))

    handler.do_GET()

    assert responses[0][0] == 200
    assert responses[0][1]["total"] == 1
    assert [item["trace_id"] for item in responses[0][1]["items"]] == [matching]


def test_debug_trace_list_route_rejects_oversized_request_id(tmp_path, monkeypatch):
    store = DebugTraceStore(_config(tmp_path))
    app = type("App", (), {"debug_traces": store, "config": {"telemetry": {"mode": "full"}}})()
    monkeypatch.setattr(http_server, "APP", app)

    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/debug-traces?request_id=" + "x" * 161
    handler.headers = {}
    handler.command = "GET"
    handler._begin_trace = lambda path: None
    handler._require_authorized = lambda: True
    handler._authorization_succeeded = True
    handler._authorize_admin_action = lambda action: action == "debug_traces.list"
    responses = []
    handler._send = lambda status, data: responses.append((status, data))

    handler.do_GET()

    assert responses[0][0] == 400
    assert responses[0][1]["terminal"] is True
    assert responses[0][1]["retryable"] is False


@pytest.mark.parametrize("since_seq", [2**63 - 1, 2**63, 2**100])
def test_trace_detail_clamps_forward_cursor_to_sqlite_integer_range(tmp_path, since_seq):
    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="async_job", action="reason")
    store.event(trace_id, "progress", {"index": 1})

    detail = store.detail(trace_id, since_seq=since_seq)

    assert detail["success"] is True
    assert detail["events"] == []


def test_trace_detail_supports_bounded_backward_event_pages(tmp_path):
    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="async_job", action="reason")
    for index in range(5):
        store.event(trace_id, "progress", {"index": index})

    newest_older_page = store.detail(trace_id, before_seq=6, limit=2)
    oldest_page = store.detail(trace_id, before_seq=newest_older_page["events_before_seq"], limit=2)
    first_page = store.detail(trace_id, before_seq=oldest_page["events_before_seq"], limit=2)

    assert [event["seq"] for event in newest_older_page["events"]] == [4, 5]
    assert newest_older_page["events_has_more"] is True
    assert newest_older_page["events_before_seq"] == 4
    assert [event["seq"] for event in oldest_page["events"]] == [2, 3]
    assert oldest_page["events_has_more"] is True
    assert [event["seq"] for event in first_page["events"]] == [1]
    assert first_page["events_has_more"] is False


def test_backward_page_size_trimming_does_not_claim_older_events(tmp_path):
    store = DebugTraceStore(
        _config(
            tmp_path,
            max_detail_response_bytes=4096,
            max_event_bytes=16 * 1024,
            max_session_text_bytes=16 * 1024,
        )
    )
    trace_id = store.start(kind="async_job")
    store.event(trace_id, "progress", {"payload": "x" * 5000})
    encode = store._encode
    store._encode = lambda value: encode(value) + (" " * 6000 if isinstance(value, dict) and value.get("events") else "")

    detail = store.detail(trace_id, before_seq=2, limit=1, full_payload=True)

    assert detail["events"] == []
    assert detail["events_has_more"] is False


def test_forward_page_size_trimming_preserves_cursor_for_omitted_events(tmp_path):
    store = DebugTraceStore(_config(tmp_path, max_detail_response_bytes=4096))
    trace_id = store.start(kind="async_job")
    store.event(trace_id, "progress", {"index": 1})
    store.event(trace_id, "progress", {"index": 2})
    encode = store._encode
    store._encode = lambda value: encode(value) + (" " * 6000 if isinstance(value, dict) and len(value.get("events", [])) > 1 else "")

    detail = store.detail(trace_id, since_seq=0, limit=2)

    assert [event["seq"] for event in detail["events"]] == [1]
    assert detail["events_has_more"] is True
    assert detail["next_seq"] == 1


def test_trace_event_limit_evicts_whole_trace_without_trimming_payload(tmp_path):
    store = DebugTraceStore(_config(tmp_path, max_event_bytes=100, max_session_text_bytes=120))
    trace_id = store.start(kind="api_request")
    store.link(trace_id, request_id="req-1", async_job_id="job-1", scheduler_job_id="7")
    store.event(trace_id, "request_received", {"body": "x" * 1000})
    store.update(trace_id, request={"body": "y" * 1000})

    assert store.detail(trace_id)["success"] is False


def test_cleanup_deletes_terminal_traces_in_batches_and_protects_live_work(tmp_path):
    store = DebugTraceStore(_config(tmp_path, terminal_ttl_seconds=1, cleanup_batch_size=1))
    old_done = store.start(kind="async_job")
    store.finish(old_done, state="done", response={"ok": True})
    old_failed = store.start(kind="api_request")
    store.finish(old_failed, state="failed", error="bad")
    live = store.start(kind="async_job")
    store.update(live, state="running")

    future = time.time() + 100
    first = store.cleanup(now=future)
    assert first["deleted_sessions"] == 1
    assert store.detail(live)["session"]["state"] == "running"
    second = store.cleanup(now=future)
    assert second["deleted_sessions"] == 1
    assert store.detail(live)["session"]["state"] == "running"


def test_recover_incomplete_traces_marks_previous_processes_interrupted(tmp_path):
    store = DebugTraceStore(_config(tmp_path))
    queued = store.start(kind="api_request", action="/api/command")
    running = store.start(kind="async_job", action="reason")
    store.update(running, state="running")

    result = store.recover_incomplete(reason="hub restarted")

    assert result["recovered_sessions"] == 2
    assert store.detail(queued)["session"]["state"] == "failed"
    assert store.detail(running)["session"]["error"] == "hub restarted"
    assert store.detail(running)["terminal"] is True


def test_event_count_and_session_text_caps_evict_whole_trace(tmp_path):
    store = DebugTraceStore(_config(tmp_path, max_events_per_session=3, max_session_text_bytes=1024))
    trace_id = store.start(kind="async_job")
    store.event(trace_id, "one", {"text": "a"})
    store.event(trace_id, "two", {"text": "b"})
    store.event(trace_id, "three", {"text": "c"})
    store.update(trace_id, request={"body": "x" * 1000}, response={"text": "y" * 1000})

    assert store.detail(trace_id)["success"] is False


def test_http_trace_finisher_does_not_hide_a_failed_terminal_write(monkeypatch):
    from local_ai_hub import http_server

    class Store:
        def __init__(self):
            self.calls = 0

        def finish(self, trace_id, **kwargs):
            self.calls += 1
            return self.calls > 1

    class App:
        debug_traces = Store()

    handler = http_server.Handler.__new__(http_server.Handler)
    handler._debug_trace_id = "trace-id"
    handler._debug_trace_finished = False
    monkeypatch.setattr(http_server, "APP", App())

    handler._finish_debug_trace(200, {"success": True})

    assert App.debug_traces.calls == 2
    assert handler._debug_trace_finished is True


def test_http_trace_failure_keeps_safe_response_reason(monkeypatch):
    from local_ai_hub import http_server

    class Store:
        def __init__(self):
            self.output = None
            self.response = None
            self.finish_args = None

        def update(self, trace_id, **kwargs):
            self.output = kwargs.get("output")
            self.response = kwargs.get("response")

        def finish(self, trace_id, **kwargs):
            self.finish_args = kwargs
            return True

    class App:
        debug_traces = Store()

    handler = http_server.Handler.__new__(http_server.Handler)
    handler._debug_trace_id = "trace-id"
    handler._debug_trace_finished = False
    handler._debug_stream_capture = False
    monkeypatch.setattr(http_server, "APP", App())

    handler._finish_debug_trace(
        400,
        {
            "success": False,
            "error": "Cannot determine migration drift without a live SQLite database",
        },
    )

    assert App.debug_traces.finish_args == {
        "state": "failed",
        "error": "Cannot determine migration drift without a live SQLite database",
    }
    assert App.debug_traces.output is None
    assert App.debug_traces.response["error"] == "Cannot determine migration drift without a live SQLite database"
    assert App.debug_traces.response["http_status_code"] == 400
    assert handler._debug_trace_finished is True


def test_model_request_promotes_model_to_trace_summary(tmp_path):
    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="async_job")

    from local_ai_hub.debug_traces import DebugTraceObserver

    DebugTraceObserver(store, trace_id).model_request({"model": "qwen2.5-coder:7b", "messages": []})

    assert store.detail(trace_id)["session"]["model"] == "qwen2.5-coder:7b"


def test_missing_debug_trace_detail_returns_not_found(monkeypatch):
    class DebugTraces:
        enabled = True
        TERMINAL_STATES = set()

        def detail(
            self,
            trace_id,
            *,
            since_seq,
            limit=100,
            max_bytes=8 * 1024 * 1024,
            before_seq=0,
            full_payload=False,
            content_field="",
            content_offset=0,
        ):
            return {"success": False, "error": "trace not found"}

    class App:
        debug_traces = DebugTraces()

    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/debug-traces/missing-trace"
    handler.headers = {}
    handler.command = "GET"
    handler._begin_trace = lambda path: None
    handler._require_authorized = lambda: True
    responses = []
    handler._send = lambda status, data: responses.append((status, data))
    monkeypatch.setattr(http_server, "APP", App())
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args, **_kwargs: None)

    handler.do_GET()

    assert responses == [(404, {"success": False, "error": "trace not found"})]


def test_trace_detail_http_clamps_page_parameters_and_maps_oversize(tmp_path, monkeypatch):
    from types import SimpleNamespace

    store = DebugTraceStore(_config(tmp_path, max_event_bytes=8192))
    trace_id = store.start(kind="api_request", agent="codex", action="/api/reason")
    store.event(trace_id, "output_delta", {"text": "x" * 6000})
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        debug_traces=store,
        async_jobs=SimpleNamespace(path=tmp_path / "jobs.sqlite3"),
    ))
    mode_api = SimpleNamespace(
        load_operational_mode=lambda *, state_dir: SimpleNamespace(mode="active", degraded=False),
        operational_mode_gate_error=lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(http_server, "_operational_mode_api", lambda: mode_api)

    def get(path):
        handler = http_server.Handler.__new__(http_server.Handler)
        handler.path = path
        handler.client_address = ("127.0.0.1", 12345)
        handler.headers = {}
        handler._begin_trace = lambda _path: None
        handler._require_authorized = lambda: True
        handler._reconcile_debug_trace = lambda session: session
        handler.responses = []
        handler._send = lambda status, data: handler.responses.append((status, data))
        handler.do_GET()
        return handler.responses

    oversized = get(
        f"/api/debug-traces/{trace_id}?since_seq=-3&limit=999999999&max_bytes=4096"
    )
    assert oversized[0][0] == 413
    assert oversized[0][1]["error_code"] == "trace_detail_oversize"
    assert oversized[0][1]["next_seq"] == 0
    assert oversized[0][1]["max_bytes"] == 4096
    assert oversized[0][1]["response_bytes"] <= 4096
    assert oversized[0][1]["response_bytes"] == len(http_server._json_bytes(oversized[0][1]))

    complete = get(
        f"/api/debug-traces/{trace_id}?since_seq=-3&limit=999999999&max_bytes=999999999"
    )
    assert complete[0][0] == 200
    assert complete[0][1]["limit"] == 1000
    assert complete[0][1]["max_bytes"] == 8 * 1024 * 1024
    assert complete[0][1]["next_seq"] == 1
    assert complete[0][1]["events"][0]["payload"]["text"] == "x" * 6000
    assert complete[0][1]["response_bytes"] <= 8 * 1024 * 1024
    assert complete[0][1]["response_bytes"] == len(http_server._json_bytes(complete[0][1]))

    default_budget = get(f"/api/debug-traces/{trace_id}")
    assert default_budget[0][0] == 200
    assert default_budget[0][1]["max_bytes"] == 8 * 1024 * 1024
    assert default_budget[0][1]["response_bytes"] <= 8 * 1024 * 1024


def test_trace_detail_http_rebuilds_page_after_reconciliation(tmp_path, monkeypatch):
    from types import SimpleNamespace

    class DebugTraces:
        TERMINAL_STATES = {"done", "failed", "cancelled", "expired"}

        def __init__(self):
            self.calls = []

        def detail(self, trace_id, **kwargs):
            self.calls.append((trace_id, kwargs))
            session = {"state": "running", "error": ""} if len(self.calls) == 1 else {
                "state": "done", "error": "", "finished_at": 1.0,
            }
            result = {
                "success": True,
                "session": session,
                "events": [],
                "terminal": session["state"] in self.TERMINAL_STATES,
                "response_bytes": 0,
            }
            for _ in range(5):
                size = len(http_server._json_bytes(result))
                if result["response_bytes"] == size:
                    break
                result["response_bytes"] = size
            return result

    traces = DebugTraces()
    traces.enabled = True
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        debug_traces=traces,
        async_jobs=SimpleNamespace(path=tmp_path / "jobs.sqlite3"),
    ))
    mode_api = SimpleNamespace(
        load_operational_mode=lambda *, state_dir: SimpleNamespace(mode="active", degraded=False),
        operational_mode_gate_error=lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(http_server, "_operational_mode_api", lambda: mode_api)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/debug-traces/trace-1?since_seq=0&limit=2&max_bytes=4096"
    handler.client_address = ("127.0.0.1", 12345)
    handler.headers = {}
    handler._begin_trace = lambda _path: None
    handler._require_authorized = lambda: True
    handler._reconcile_debug_trace = lambda session: session.update(state="done", finished_at=1.0) or session
    handler.responses = []
    handler._send = lambda status, data: handler.responses.append((status, data))

    handler.do_GET()

    assert len(traces.calls) == 2
    assert traces.calls[0] == traces.calls[1]
    assert handler.responses[0][0] == 200
    assert handler.responses[0][1]["session"]["state"] == "done"
    assert handler.responses[0][1]["terminal"] is True
    assert handler.responses[0][1]["response_bytes"] == len(http_server._json_bytes(handler.responses[0][1]))



def test_full_payload_detail_marks_content_beyond_preview_as_retrievable(tmp_path):
    store = DebugTraceStore(_config(tmp_path, max_session_text_bytes=2 * 1024 * 1024))
    trace_id = store.start(kind="async_job", action="reason")
    output = "x" * 600_000
    store.update(trace_id, output=output)

    detail = store.detail(trace_id, full_payload=True)

    assert detail["full_payload_requested"] is True
    assert detail["payload_truncated"] is False
    assert detail["session"]["output"]["has_more"] is True
    assert detail["session"]["output"]["original_chars"] == len(output)
    assert len(detail["session"]["output"]["preview"]) < len(output)


def test_full_payload_content_pages_reconstruct_retained_session_and_event_data(tmp_path):
    store = DebugTraceStore(_config(
        tmp_path,
        max_session_text_bytes=2 * 1024 * 1024,
        max_event_bytes=4096,
        max_detail_response_bytes=4096,
    ))
    trace_id = store.start(kind="async_job", action="reason")
    output = "start-秘密-😀-" + "x" * 5000 + "-end"
    response = {"message": "結果-" + "y" * 1500}
    event_payload = {"prompt": "入力-" + "z" * 1000}
    store.event(trace_id, "model_request", event_payload)
    store.update(trace_id, output=output)
    store.finish(trace_id, state="done", response=response)

    def collect(field):
        parts = []
        offset = 0
        while True:
            detail = store.detail(
                trace_id,
                full_payload=True,
                content_field=field,
                content_offset=offset,
            )
            assert detail["success"] is True
            page = detail["content_page"]
            assert len(json.dumps(detail, ensure_ascii=False).encode("utf-8")) <= store.max_detail_response_bytes
            assert page["offset"] == offset
            parts.append(page["text"])
            if not page["has_more"]:
                break
            assert page["next_offset"] > offset
            offset = page["next_offset"]
        return "".join(parts)

    assert collect("output") == output
    assert json.loads(collect("response")) == response
    assert json.loads(collect("event:1")) == event_payload
    last_page = store.detail(trace_id, full_payload=True, content_field="output", content_offset=2**63 - 1)
    assert last_page["success"] is True
    assert last_page["content_page"]["offset"] == len(output)


def test_full_payload_content_page_shrinks_to_hard_wire_budget(tmp_path):
    store = DebugTraceStore(_config(
        tmp_path,
        max_session_text_bytes=2 * 1024 * 1024,
        max_detail_response_bytes=400,
    ))
    trace_id = store.start(kind="async_job", action="reason")
    output = "😀" * 1000
    store.update(trace_id, output=output)

    page = store.detail(trace_id, full_payload=True, content_field="output")

    assert page["success"] is True, page
    content = page["content_page"]
    assert content["text"] and output.startswith(content["text"])
    assert content["next_offset"] == len(content["text"])
    assert content["has_more"] is True
    assert page["response_bytes"] <= store.max_detail_response_bytes


def test_large_unicode_content_pages_use_indexed_chunks_at_late_offsets(tmp_path):
    store = DebugTraceStore(_config(
        tmp_path,
        max_session_text_bytes=8 * 1024 * 1024,
        max_event_bytes=4 * 1024 * 1024,
        max_detail_response_bytes=4096,
    ))
    trace_id = store.start(kind="async_job", action="reason")
    output = "秘密😀" * 100_000
    response = {"answer": "結果🛰️" * 30_000}
    event_payload = {"prompt": "入力🪷" * 25_000}
    store.update(trace_id, output=output, response=response)
    store.event(trace_id, "model_request", event_payload)

    offset = len(output) - 700
    output_page = store.detail(
        trace_id, full_payload=True, content_field="output", content_offset=offset
    )
    response_text = store._encode(response)
    response_offset = len(response_text) - 350
    response_page = store.detail(
        trace_id, full_payload=True, content_field="response", content_offset=response_offset
    )
    event_text = store._encode(event_payload)
    event_offset = len(event_text) - 450
    event_page = store.detail(
        trace_id, full_payload=True, content_field="event:1", content_offset=event_offset
    )

    assert output_page["success"] is True
    assert output_page["content_page"]["text"] == output[offset:offset + 256]
    assert output_page["content_page"]["total_chars"] == len(output)
    assert response_page["success"] is True
    assert response_page["content_page"]["text"] == response_text[response_offset:response_offset + 256]
    assert response_page["content_page"]["total_chars"] == len(response_text)
    assert event_page["success"] is True
    assert event_page["content_page"]["text"] == event_text[event_offset:event_offset + 256]
    assert event_page["content_page"]["total_chars"] == len(event_text)

    with closing(store._connect()) as con:
        max_chunk_chars = con.execute(
            "SELECT MAX(length(chunk_text)) FROM trace_content_chunks WHERE trace_id=?",
            (trace_id,),
        ).fetchone()[0]
        preview_chars = con.execute(
            "SELECT length(output_text) FROM traces WHERE trace_id=?", (trace_id,)
        ).fetchone()[0]
        event_preview_chars = con.execute(
            "SELECT length(payload_json) FROM trace_events WHERE trace_id=? AND seq=1",
            (trace_id,),
        ).fetchone()[0]
        plan = con.execute(
            "EXPLAIN QUERY PLAN SELECT chunk_index,chunk_text FROM trace_content_chunks "
            "WHERE trace_id=? AND content_field=? AND event_seq=? AND chunk_index>=? "
            "AND chunk_index<? ORDER BY chunk_index LIMIT ?",
            (trace_id, "output", 0, 10, 11, 2),
        ).fetchall()

    assert max_chunk_chars <= store.CONTENT_CHUNK_CHARS
    assert preview_chars <= store.CONTENT_PREVIEW_CHARS
    assert event_preview_chars <= store.CONTENT_PREVIEW_CHARS
    assert any("SEARCH" in str(row[3]) and "trace_content_chunks" in str(row[3]) for row in plan)


def test_oversized_event_evicts_whole_trace_instead_of_truncating(tmp_path):
    store = DebugTraceStore(_config(tmp_path, max_event_bytes=256, max_session_text_bytes=1024))
    trace_id = store.start(kind="async_job", action="reason")
    store.event(trace_id, "model_request", {"prompt": "p" * 2000})

    detail = store.detail(trace_id, full_payload=True)
    assert detail["success"] is False


def test_oversized_session_content_evicts_whole_trace_instead_of_truncating(tmp_path):
    store = DebugTraceStore(_config(tmp_path, max_session_text_bytes=1024))
    trace_id = store.start(kind="async_job", action="reason")
    store.update(trace_id, output="o" * 6000, request={"body": "r" * 6000})

    detail = store.detail(trace_id, full_payload=True)
    assert detail["success"] is False


def test_http_trace_request_capture_preserves_complete_payload_when_enabled(tmp_path):
    from local_ai_hub.http_server import Handler

    captured = Handler._safe_debug_trace_request({
        "prompt": "keep this trace content",
        "headers": {"authorization": "Bearer header-secret", "nested": {"api_key": "secret-key", "db_password": "database-secret", "GITHUB_TOKEN": "github-secret"}},
        "note": 'ordinary text with Bearer inline-secret and JSON {"OPENAI_API_KEY":"inline-key","total_tokens":23}',
        "input_tokens": 19,
        "total_tokens": 23,
    })

    assert captured["prompt"] == "keep this trace content"
    assert captured["headers"]["authorization"] == "Bearer header-secret"
    assert captured["headers"]["nested"]["api_key"] == "secret-key"
    assert captured["headers"]["nested"]["db_password"] == "database-secret"
    assert captured["headers"]["nested"]["GITHUB_TOKEN"] == "github-secret"
    assert captured["note"] == 'ordinary text with Bearer inline-secret and JSON {"OPENAI_API_KEY":"inline-key","total_tokens":23}'
    assert captured["input_tokens"] == 19
    assert captured["total_tokens"] == 23
    assert "capture_status" not in captured
    assert all(secret in json.dumps(captured) for secret in ("header-secret", "secret-key", "database-secret", "github-secret", "inline-secret", "inline-key"))

    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="api_request")
    store.update(trace_id, request={
        "prompt": "ordinary prompt stays visible",
        "authorization": "Bearer store-secret",
        "nested": {"access_token": "store-token"},
        "input_tokens": 23,
    })
    store.event(trace_id, "request_body_captured", {"authorization": "Bearer event-secret", "input": "event content stays visible"})
    stored = store.detail(trace_id, full_payload=True)["session"]["request"]
    assert stored["prompt"] == "ordinary prompt stays visible"
    assert stored["authorization"] == "Bearer store-secret"
    assert stored["nested"]["access_token"] == "store-token"
    assert stored["input_tokens"] == 23
    assert store.append_output(trace_id, "visible output; Bearer streamed-secret") is True
    assert store.finish(trace_id, state="failed", error="request failed api_key=error-secret") is True
    finished = store.detail(trace_id, full_payload=True)
    assert "visible output" in finished["session"]["output"]
    assert "Bearer streamed-secret" in json.dumps(finished)
    assert "Bearer event-secret" in json.dumps(finished)
    assert "event content stays visible" in json.dumps(finished)
    assert "api_key=error-secret" in json.dumps(finished)
    assert all(secret in json.dumps(finished) for secret in ("store-secret", "store-token", "event-secret", "streamed-secret", "error-secret"))


def test_http_trace_request_metadata_keeps_complete_project_path():
    from local_ai_hub.http_server import Handler

    captured = Handler._safe_debug_trace_request(
        {"project": "", "root": r"C:\work\project-alpha", "prompt": "private prompt"}
    )

    assert captured["project"] == ""
    assert captured["root"] == r"C:\work\project-alpha"
    assert captured["prompt"] == "private prompt"
    assert r"C:\work\project-alpha" in captured["root"]


def test_captured_semantic_payload_preserves_legacy_tenant_text(tmp_path):
    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="api_request", action="/api/reason")
    store.update(trace_id, request={"prompt": "Explain the legacy tenant label in this quoted document."})

    request = store.detail(trace_id, full_payload=True)["session"]["request"]
    assert request["prompt"] == "Explain the legacy tenant label in this quoted document."


def test_debug_trace_route_forwards_bounded_content_page_cursor(monkeypatch):
    class DebugTraces:
        enabled = True
        TERMINAL_STATES = set()
        captured = None

        def detail(self, trace_id, **kwargs):
            self.captured = (trace_id, kwargs)
            return {"success": True, "content_page": {"field": "output", "offset": 128}}

    class App:
        debug_traces = DebugTraces()

    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/debug-traces/trace-1?full=1&content_field=output&content_offset=128"
    handler.headers = {}
    handler.command = "GET"
    handler._begin_trace = lambda path: None
    handler._require_authorized = lambda: True
    handler._authorization_succeeded = True
    responses = []
    handler._send = lambda status, data: responses.append((status, data))
    monkeypatch.setattr(http_server, "APP", App())

    handler.do_GET()

    assert App.debug_traces.captured == (
        "trace-1",
        {
            "since_seq": 0,
            "limit": 100,
            "max_bytes": http_server.DEBUG_TRACE_HTTP_MAX_BYTES,
            "before_seq": 0,
            "full_payload": True,
            "content_field": "output",
            "content_offset": 128,
        },
    )
    assert responses == [(200, {"success": True, "content_page": {"field": "output", "offset": 128}})]


@pytest.mark.parametrize("since_seq", [2**63 - 1, 2**63, 2**100])
def test_trace_detail_clamps_forward_cursor_without_replaying_events(tmp_path, since_seq):
    store = DebugTraceStore(_config(tmp_path))
    trace_id = store.start(kind="async_job", action="reason")
    store.event(trace_id, "progress", {"index": 1})

    detail = store.detail(trace_id, since_seq=since_seq)

    assert detail["success"] is True
    assert detail["cursor_reset"] is False
    assert detail["first_retained_seq"] == 1
    assert detail["next_seq"] == min(since_seq, 2**63 - 1)
    assert detail["events"] == []


def test_removed_browser_paths_are_not_monitor_paths():
    from local_ai_hub.http_server import MONITOR_PATHS

    assert "/dashboard" not in MONITOR_PATHS
    assert "/favicon.ico" not in MONITOR_PATHS
