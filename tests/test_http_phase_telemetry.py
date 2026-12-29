import pytest

from local_ai_hub.http_server import Handler, RequestBodyError, _journal_outcome_success, _response_phase_latency, _telemetry_http_outcome
from local_ai_hub.token_accounting import finalize_tool_accounting


def test_response_phase_latency_reads_only_nonnegative_latency_metadata():
    assert _response_phase_latency({"latency": {"queue_wait_ms": 0, "service_ms": -1}}) == {"queue_wait_ms": 0.0}


def test_response_phase_latency_ignores_malformed_metadata():
    assert _response_phase_latency({"latency": "not-an-object"}) == {}


def test_terminal_client_result_is_not_stored_as_recovery_failure():
    assert _journal_outcome_success(200, {"success": False, "terminal": True}) is True


@pytest.mark.parametrize("reported_success", [False, True])
def test_outcome_unknown_is_not_counted_as_http_reliability_success(reported_success):
    assert _telemetry_http_outcome(200, {
        "success": reported_success,
        "terminal": True,
        "outcome_unknown": True,
    }) == (False, "outcome_unknown", True)


def test_tool_accounting_accepts_current_signed_event_shape():
    event = finalize_tool_accounting(
        tool_name="local_ai_repo",
        arguments={"action": "search", "root": "C:/repo"},
        response={"success": True},
        measured={"gross_cloud_tokens_avoided_est": 100},
    )
    event.update({"agent": "agent", "created_at": 1.0})

    assert len(event) > 24
    Handler._validate_payload("/api/telemetry/tool-accounting", {"events": [event]})


@pytest.mark.parametrize(("path", "payload", "field"), [
    ("/api/code/symbol", {"root": ".", "symbol": ""}, "symbol"),
    ("/api/code-intelligence/query", {"root": ".", "action": "search", "query": ""}, "query"),
    ("/api/code/diagnostics", {"root": ".", "path": ""}, "path"),
])
def test_code_requests_reject_empty_required_inputs(path, payload, field):
    with pytest.raises(RequestBodyError, match=field):
        Handler._validate_payload(path, payload)


def test_json_response_records_live_http_completion(monkeypatch):
    from types import SimpleNamespace
    import time

    import local_ai_hub.http_server as http_server

    events = []

    class Telemetry:
        def record_http(self, **event):
            event["event_type"] = "http"
            events.append(event)

    app = SimpleNamespace(
        telemetry=Telemetry(),
        config={"observability": {"exclude_http_paths": []}},
        debug_traces=None,
    )
    monkeypatch.setattr(http_server, "APP", app)

    handler = object.__new__(Handler)
    handler.headers = {}
    handler.command = "GET"
    handler.path = "/api/status"
    handler._trace_request_id = "request-123"
    handler._trace_id = "trace-123"
    handler._request_path = "/"
    handler._request_started = time.perf_counter()
    handler._telemetry_finished = False
    handler._debug_trace_id = ""
    handler.close_connection = False
    handler.wfile = SimpleNamespace(write=lambda body: len(body))
    handler.send_response = lambda _status: None
    handler.send_header = lambda _name, _value: None
    handler.end_headers = lambda: None
    handler._common_headers = lambda: None

    handler._close_trace_context = lambda: None
    handler._send(
        200,
        {"success": True},
        raw_body=b"<html><body>ok</body></html>",
        content_type="text/html; charset=utf-8",
    )

    assert len(events) == 1
    assert events[0]["event_type"] == "http"
    assert events[0]["request_id"] == "request-123"
    assert events[0]["status_code"] == 200
    assert events[0]["response_bytes"] > 0


@pytest.fixture
def rag_http_handler(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    import time
    import local_ai_hub.http_server as http_server

    telemetry = Mock()
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        telemetry=telemetry, config={"observability": {"exclude_http_paths": []}},
        debug_traces=None, endpoint_stats=None,
    ))
    handler = object.__new__(Handler)
    handler.headers = {}
    handler.command = "POST"
    handler.path = handler._request_path = "/api/rag/search"
    handler._request_started = time.perf_counter()
    handler._telemetry_finished = False
    handler._trace_request_id = "request-rag"
    handler._trace_id = "trace-rag"
    handler._finish_debug_trace = lambda *_a, **_kw: None
    handler._close_trace_context = lambda: None
    handler._agent = lambda: "codex"
    handler.close_connection = False
    handler.wfile = SimpleNamespace(write=lambda body: len(body))
    handler.send_response = lambda _status: None
    handler.send_header = lambda _name, _value: None
    handler.end_headers = lambda: None
    handler._common_headers = lambda **_kwargs: None
    return handler, telemetry


@pytest.mark.parametrize("detail", [{}, {"error": ""}])
def test_rag_http_500_without_message_records_safe_error(rag_http_handler, detail):
    handler, telemetry = rag_http_handler
    handler._send(500, {"success": False, "terminal": True, "retryable": False,
                        "detail": "private text", **detail})
    telemetry.record_http.assert_called_once()
    telemetry.record_error.assert_called_once()
    call = telemetry.record_error.call_args
    assert call.args == ("http", "/api/rag/search", "HTTP 500")
    assert call.kwargs["request_id"] == "request-rag"
    assert call.kwargs["retryable"] is False
    assert call.kwargs["error_type_override"] == "http_error"


def test_rag_http_records_only_measured_retrieval_retries(rag_http_handler):
    handler, telemetry = rag_http_handler
    handler._send(200, {"success": True, "retrieval_execution": {
        "scope": "uncached_retrieval", "computations": 2,
        "retry_count": 1, "retry_count_measured": True,
    }})
    assert telemetry.record_http.call_args.kwargs["retry_count"] == 1


def test_json_response_records_safe_project_name_in_http_history(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import time

    import local_ai_hub.http_server as http_server
    from local_ai_hub.telemetry import TelemetryStore

    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        telemetry=store,
        config={"observability": {"exclude_http_paths": []}},
        debug_traces=None,
    ))

    handler = object.__new__(Handler)
    handler.headers = {}
    handler.command = "POST"
    handler.path = "/api/repo/state"
    handler._request_path = handler.path
    handler._request_started = time.perf_counter()
    handler._telemetry_finished = False
    handler._trace_request_id = "request-project-scope"
    handler._trace_id = "trace-project-scope"
    handler._finish_debug_trace = lambda *_args, **_kwargs: None
    handler._close_trace_context = lambda: None
    handler._agent = lambda: "codex"
    handler.close_connection = False
    handler.wfile = SimpleNamespace(write=lambda body: len(body))
    handler.send_response = lambda _status: None
    handler.send_header = lambda _name, _value: None
    handler.end_headers = lambda: None
    handler._common_headers = lambda **_kwargs: None

    try:
        handler._send(200, {"success": True, "root": "C:\\Users\\FixtureUser\\.local-ai-hub"})
        assert store.flush(1)
        recent = store.recent_http()
        assert recent[0]["root"] == ".local-ai-hub"
        con = store._connect()
        try:
            row = con.execute(
                "SELECT root FROM events WHERE event_type='http' AND action=?",
                ("/api/repo/state",),
            ).fetchone()
        finally:
            con.close()
        assert row == (".local-ai-hub",)
    finally:
        store.close()


def test_http_failure_preserves_explicit_terminal_retryable_metadata(monkeypatch):
    from types import SimpleNamespace
    import time

    import local_ai_hub.http_server as http_server

    events = []
    errors = []

    class Telemetry:
        def record_http(self, **event):
            events.append(event)

        def record_error(self, *args, **kwargs):
            errors.append((args, kwargs))

    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        telemetry=Telemetry(),
        config={"observability": {"exclude_http_paths": []}},
        debug_traces=None,
        endpoint_stats=None,
    ))
    handler = object.__new__(Handler)
    handler.headers = {}
    handler.command = "POST"
    handler.path = "/api/repo/find_files"
    handler._request_path = handler.path
    handler._request_started = time.perf_counter()
    handler._telemetry_finished = False
    handler._trace_request_id = "req-find-files"
    handler._trace_id = ""
    handler._request_root = ""
    handler._finish_debug_trace = lambda *_args, **_kwargs: None
    handler._close_trace_context = lambda: None
    handler._agent = lambda: "antigravity"
    handler.close_connection = False
    handler.wfile = SimpleNamespace(write=lambda body: len(body))
    handler.send_response = lambda _status: None
    handler.send_header = lambda _name, _value: None
    handler.end_headers = lambda: None
    handler._common_headers = lambda **_kwargs: None

    handler._send(503, {
        "success": False,
        "status_code": 503,
        "error": "file inventory exceeded its path limit",
        "terminal": True,
        "retryable": False,
    })

    assert events[0]["terminal"] is True
    assert events[0]["retryable"] is False
    assert errors[0][1]["retryable"] is False


def test_http_failure_log_includes_request_id_without_exception_message():
    import local_ai_hub.http_server as http_server

    class Logger:
        calls = []

        def error(self, message, *args):
            self.calls.append((message, args))

    logger = Logger()
    http_server._log_http_failure(
        logger,
        "POST",
        "/api/async-jobs?secret=must-not-log",
        RuntimeError("private request content"),
        request_id="req-async-500",
    )

    rendered = logger.calls[0][0] % logger.calls[0][1]
    assert "request_id=req-async-500" in rendered
    assert "private request content" not in rendered
    assert "secret=must-not-log" not in rendered
