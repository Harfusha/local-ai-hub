import io
import json
from types import SimpleNamespace

from local_ai_hub import http_server


def test_status_wire_preserves_only_valid_trace_reference_with_diagnostics_off(monkeypatch):
    trace_id = "a" * 32
    app = SimpleNamespace(
        config={"telemetry": {"mode": "off"}},
        debug_traces=SimpleNamespace(enabled=False),
        realtime_status=lambda **_kwargs: {
            "success": True,
            "observability": {"recent_http": [
                {"debug_trace_id": trace_id, "request_id": "private-client-id", "duration_ms": 12},
                {"debug_trace_id": "client-controlled", "request_id": "other-private-id"},
            ]},
        },
    )
    monkeypatch.setattr(http_server, "APP", app)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/status"
    handler.command = "GET"
    handler.headers = {}
    handler.server = None
    handler.wfile = io.BytesIO()
    statuses = []
    handler.send_response = statuses.append
    handler.send_header = lambda *_args: None
    handler.end_headers = lambda: None
    handler._common_headers = lambda: None
    handler._finish_debug_trace = lambda *_args: None
    handler._close_trace_context = lambda: None

    handler._handle_api_status("/api/status", {}, False)

    assert statuses == [200]
    rows = json.loads(handler.wfile.getvalue())["observability"]["recent_http"]
    assert rows[0]["debug_trace_id"] == trace_id
    assert rows[1]["debug_trace_id"] is None
    assert all("request_id" not in row for row in rows)
