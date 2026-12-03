from __future__ import annotations

import io
import logging
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub import http_server
from local_ai_hub.agent_events import AgentEvent, AgentStateStore


def stream_handler(monkeypatch, tmp_path):
    store = AgentStateStore(tmp_path / "events.sqlite3")
    app = SimpleNamespace(
        agent_state=store,
        config={"server": {"max_stream_duration_seconds": 1}},
        logger=logging.getLogger(__name__),
        recovery=SimpleNamespace(finish=Mock()),
        telemetry=SimpleNamespace(record_http=Mock(), record_error=Mock()),
    )
    monkeypatch.setattr(http_server, "APP", app)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/agent-state/events/stream"
    handler.headers = {}
    handler.wfile = io.BytesIO()
    handler._journal_request_id = "stream-request"
    handler._agent = lambda: "test-agent"
    handler._finish_debug_trace = Mock()
    handler._close_trace_context = Mock()
    handler.send_response = Mock()
    handler.send_header = Mock()
    handler._common_headers = Mock()
    handler.end_headers = Mock()
    return handler, app


@pytest.mark.parametrize("stage", ["send_response", "_common_headers", "end_headers"])
@pytest.mark.parametrize("failure", [BrokenPipeError, RuntimeError])
def test_stream_releases_subscription_when_header_setup_fails(
    monkeypatch, tmp_path, stage, failure,
):
    handler, app = stream_handler(monkeypatch, tmp_path)

    def fail_headers(*_args, **_kwargs):
        assert len(app.agent_state._subscribers) == 1
        raise failure("header setup failed")

    setattr(handler, stage, fail_headers)
    if issubclass(failure, OSError):
        handler._stream_agent_events(stream_id="task-1", timeout=0.01)
        app.recovery.finish.assert_called_once()
        assert app.recovery.finish.call_args.args[1] is False
    else:
        with pytest.raises(failure, match="header setup failed"):
            handler._stream_agent_events(stream_id="task-1", timeout=0.01)

    with app.agent_state._subscribers_lock:
        assert app.agent_state._subscribers == []


def test_invalid_stream_configuration_does_not_leave_a_subscription(monkeypatch, tmp_path):
    handler, app = stream_handler(monkeypatch, tmp_path)
    app.config["server"]["max_stream_duration_seconds"] = "invalid-duration"

    with pytest.raises(ValueError):
        handler._stream_agent_events(stream_id="task-1", timeout=0.01)

    with app.agent_state._subscribers_lock:
        assert app.agent_state._subscribers == []


def test_initial_replay_failure_records_the_actual_http_status(monkeypatch, tmp_path):
    handler, app = stream_handler(monkeypatch, tmp_path)
    monkeypatch.setattr(app.agent_state, "event_page", Mock(side_effect=TimeoutError("busy")))

    handler._stream_agent_events(stream_id="task-1", timeout=0.01)

    handler.send_response.assert_called_once_with(503)
    assert handler._finish_debug_trace.call_args.args[0] == 503
    assert app.recovery.finish.call_args.kwargs["status_code"] == 503
    assert app.telemetry.record_http.call_args.kwargs["status_code"] == 503
    assert app.recovery.finish.call_args.args[1] is False
    assert app.telemetry.record_http.call_args.kwargs["success"] is False
    handler._close_trace_context.assert_called_once()
    with app.agent_state._subscribers_lock:
        assert app.agent_state._subscribers == []


def test_body_disconnect_keeps_http_status_and_capture_failure_evidence(monkeypatch, tmp_path):
    handler, app = stream_handler(monkeypatch, tmp_path)
    app.agent_state.append(AgentEvent.create("task-1", "task.created", {}, "event-1"))
    handler.wfile = SimpleNamespace(write=Mock(side_effect=BrokenPipeError("disconnected")))
    handler._debug_stream_capture_failed = True

    handler._stream_agent_events(stream_id="task-1", timeout=0.01)

    handler.send_response.assert_called_once_with(200)
    assert handler._finish_debug_trace.call_args.args[0] == 200
    assert app.recovery.finish.call_args.kwargs["status_code"] == 200
    assert app.telemetry.record_http.call_args.kwargs["status_code"] == 200
    assert app.telemetry.record_http.call_args.kwargs["success"] is False
    receipt = app.recovery.finish.call_args.kwargs["response"]
    assert receipt == {
        "success": False,
        "streamed": True,
        "error": "client disconnected",
        "trace_capture_status": "storage_error",
    }
    assert handler._finish_debug_trace.call_args.args[1] == receipt
    handler._close_trace_context.assert_called_once()
    with app.agent_state._subscribers_lock:
        assert app.agent_state._subscribers == []


def test_unsubscribe_failure_does_not_skip_request_finalization(monkeypatch, tmp_path, caplog):
    handler, app = stream_handler(monkeypatch, tmp_path)
    unsubscribe = app.agent_state.unsubscribe

    def fail_after_unsubscribe(subscriber):
        unsubscribe(subscriber)
        raise RuntimeError("unsubscribe bookkeeping failed")

    monkeypatch.setattr(app.agent_state, "unsubscribe", fail_after_unsubscribe)

    handler._stream_agent_events(stream_id="task-1", timeout=0.01)

    app.recovery.finish.assert_called_once()
    app.telemetry.record_http.assert_called_once()
    handler._close_trace_context.assert_called_once()
    assert "event stream unsubscribe failed error_type=RuntimeError" in caplog.text
