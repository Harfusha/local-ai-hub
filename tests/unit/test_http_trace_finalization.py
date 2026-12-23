from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub.http_api_request import HttpRequestMixin


@pytest.mark.parametrize(
    ("reported", "expected_status", "expected_state"),
    [
        ([], "unknown", "outcome_unknown"),
        ({"detail": "private"}, "unknown", "outcome_unknown"),
        ("unexpected", "unknown", "outcome_unknown"),
        ("completed", "completed", "done"),
        ("interrupted", "interrupted", "failed"),
    ],
)
def test_trace_finalizes_with_bounded_write_status(monkeypatch, reported, expected_status, expected_state):
    updates = []
    finishes = []
    store = SimpleNamespace(
        update=lambda trace_id, **fields: updates.append((trace_id, fields)),
        finish=lambda trace_id, **fields: finishes.append((trace_id, fields)) or True,
    )
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(debug_traces=store))
    handler = SimpleNamespace(
        _debug_trace_id="fixture-trace",
        _safe_debug_trace_request=HttpRequestMixin._safe_debug_trace_request,
    )
    HttpRequestMixin._finish_debug_trace(
        handler, 200, {"success": True, "server_write_status": reported}, error="private exception",
    )
    assert handler._debug_trace_finished is True
    assert updates[0][1]["response"]["server_write_status"] == expected_status
    assert finishes[0][1]["state"] == expected_state
    assert "private exception" not in str(finishes)
