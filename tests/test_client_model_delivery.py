from __future__ import annotations

import json
from io import BytesIO
from urllib.error import HTTPError
from types import SimpleNamespace

import pytest

from local_ai_hub.client import HubClient
from local_ai_hub.mcp_client_adapter import _MCPHubClientAdapter
from local_ai_hub import mcp_server
from tools.desktop_dispatch_models import dispatch_models


@pytest.mark.parametrize("action", ["pull", "delete"])
def test_desktop_model_mutation_lost_response_is_not_replayed(monkeypatch, action):
    client = HubClient(auto_start=False)
    calls = []

    def lost_response(*args, **kwargs):
        calls.append(args[1])
        raise OSError("response lost after send")

    monkeypatch.setattr(client, "_open", lost_response)
    monkeypatch.setattr(client, "_online", lambda **kwargs: True)
    monkeypatch.setattr(client, "close", lambda: None)

    def read(section):
        if section == "Settings":
            return {"config": {"ollama": {"enabled": True}}}
        return {"running_status_available": True, "models": [{"name": "example:latest", "running": False}]}

    control = SimpleNamespace(_client=lambda: client, read=read)
    bridge = SimpleNamespace(text_field=lambda args, field, limit: args[field])
    result = dispatch_models(bridge, control, "model_manage", {
        "confirmed": True, "action": action, "model": "example:latest",
    })
    assert calls == ["/api/models/manage"]
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert result["terminal"] is False


@pytest.mark.parametrize(("path", "payload"), [
    ("/api/models/manage", {"action": "pull", "model": "example:latest"}),
    ("/api/models/manage", {"action": "delete", "model": "example:latest"}),
    ("/api/rag/index", {"root": "C:/repo", "delivery": "async"}),
])
def test_mutation_http_unknown_preserves_receipt_without_retry(monkeypatch, path, payload):
    client = HubClient(auto_start=False)
    calls = []
    error = {"success": False, "error": "operation still running", "outcome_unknown": True,
             "terminal": False, "retryable": False, "request_id": "req-known"}

    def respond(*args, **kwargs):
        calls.append(args[1])
        raise HTTPError(path, 503, "Unavailable", {}, BytesIO(json.dumps(error).encode()))

    monkeypatch.setattr(client, "_open", respond)
    result = _MCPHubClientAdapter(client).post(path, payload)
    assert calls == [path]
    for key in ("outcome_unknown", "terminal", "retryable", "request_id"):
        assert result[key] == error[key]


@pytest.mark.parametrize("lost", [False, True])
def test_rag_index_mcp_client_receipt_or_unknown(monkeypatch, lost):
    client = HubClient(auto_start=False)
    calls = []
    receipt = {"success": True, "job_id": "job-123", "state": "queued", "trace_id": "trace-123"}

    def respond(*args, **kwargs):
        calls.append(args[1])
        if lost:
            raise OSError("response lost after send")
        return json.dumps(receipt).encode()

    monkeypatch.setattr(client, "_open", respond)
    adapter = _MCPHubClientAdapter(client)
    result = adapter.post("/api/rag/index", {"root": "C:/repo", "delivery": "async"})
    assert calls == ["/api/rag/index"]
    if lost:
        assert result["outcome_unknown"] is True
        assert result["retryable"] is False
    else:
        _, projected = mcp_server._build_mcp_budget_payload(
            "local_ai_rag", {"action": "index", "response_profile": "minimal"}, result,
        )
        for field in ("job_id", "state", "trace_id"):
            assert projected[field] == receipt[field]
