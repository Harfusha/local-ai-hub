"""MCP status requests retain client validation and request context."""

import threading
from urllib.parse import parse_qs, urlsplit

from local_ai_hub import mcp_server
from local_ai_hub.mcp_client_adapter import _MCPHubClientAdapter


class _Client:
    def request(self, path, payload=None, *, operational_action=None, requires_heavy_work=False):
        raise AssertionError("unexpected request")

    def get(self, path, **kwargs):
        return {"path": path, "kwargs": kwargs}


def test_trace_status_forwards_cancellation_and_operational_context():
    adapter = _MCPHubClientAdapter(_Client())
    cancel = threading.Event()
    cancel_token = mcp_server.CURRENT_REQUEST_CANCEL_EVENT.set(cancel)
    context_token = mcp_server._CURRENT_OPERATIONAL_CONTEXT.set(("status", False))
    try:
        result = adapter.status("traces", min_duration_ms=12, trace_action="repo search")
    finally:
        mcp_server._CURRENT_OPERATIONAL_CONTEXT.reset(context_token)
        mcp_server.CURRENT_REQUEST_CANCEL_EVENT.reset(cancel_token)
    assert urlsplit(result["path"]).path == "/api/debug-traces"
    assert parse_qs(urlsplit(result["path"]).query) == {
        "min_duration_ms": ["12"], "action": ["repo search"], "limit": ["20"],
    }
    assert result["kwargs"]["cancel_event"] is cancel
    assert result["kwargs"]["operational_action"] == "status"
    assert result["kwargs"]["requires_heavy_work"] is False


def test_status_rejects_invalid_or_inapplicable_trace_filters():
    adapter = _MCPHubClientAdapter(_Client())
    assert adapter.status("traces", min_duration_ms=True)["status_code"] == 400
    assert adapter.status("traces", trace_action="x" * 65)["status_code"] == 400
    result = adapter.status("brief", trace_action="search")
    assert result["status_code"] == 400 and result["terminal"] and not result["retryable"]


def test_live_status_scope_is_encoded_as_one_query_value():
    adapter = _MCPHubClientAdapter(_Client())
    result = adapter.status("brief", scope="process&light=0")
    assert parse_qs(urlsplit(result["path"]).query) == {
        "light": ["1"], "scope": ["process&light=0"], "detail": ["brief"],
    }
