import json
from urllib.error import URLError

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.client import CURRENT_REQUEST_ATTEMPTS, HubClient
from local_ai_hub.mcp_instrumentation import _instrumented_tool


def make_client(tmp_path):
    config_path = tmp_path / "client.toml"
    config_path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind="127.0.0.1"\nport=18765\n'
        f'state_dir="{(tmp_path / "state").as_posix()}"\n'
        "[client]\nmax_request_timeout_seconds=5\n",
        encoding="utf-8",
    )
    return HubClient(config_path=str(config_path), auto_start=False)


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_transport_reconnect_is_counted(tmp_path, monkeypatch, method):
    client = make_client(tmp_path)
    calls = []

    def open_request(*args, **kwargs):
        calls.append(args[0])
        if len(calls) == 1:
            error = URLError("connection failed")
            error.request_not_sent = True
            raise error
        return b'{"success":true}'

    monkeypatch.setattr(client, "_open", open_request)
    attempts = []
    token = CURRENT_REQUEST_ATTEMPTS.set(attempts)
    try:
        if method == "GET":
            result = client.get("/api/live/status", timeout=2)
        else:
            result = client.request("/api/show", {}, timeout=2, replay_safe=True, request_id="fixture")
    finally:
        CURRENT_REQUEST_ATTEMPTS.reset(token)
    assert result["success"] is True
    assert calls == [method, method]
    assert [ordinal for _, ordinal in attempts] == [1, 2]


def test_ambiguous_post_does_not_retry(tmp_path, monkeypatch):
    client = make_client(tmp_path)
    calls = []

    def open_request(*args, **kwargs):
        calls.append(args[0])
        raise URLError("response lost")

    monkeypatch.setattr(client, "_open", open_request)
    attempts = []
    token = CURRENT_REQUEST_ATTEMPTS.set(attempts)
    try:
        result = client.request("/api/command", {}, timeout=2, replay_safe=False)
    finally:
        CURRENT_REQUEST_ATTEMPTS.reset(token)
    assert calls == ["POST"]
    assert result["outcome_unknown"] is True
    assert [ordinal for _, ordinal in attempts] == [1]


def test_instrumentation_counts_without_diagnostics(monkeypatch):
    captured = []
    monkeypatch.setattr(mcp_server, "CFG", {"telemetry": {"mode": "full"}})
    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda _: False)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **kwargs: captured.append(kwargs))
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *args, **kwargs: None)

    @_instrumented_tool(mcp_server)
    def local_ai_repo(action):
        CURRENT_REQUEST_ATTEMPTS.get().extend([("a", 1), ("a", 2), ("b", 1)])
        return {"success": True}

    local_ai_repo(action="search")
    assert captured[-1]["measured"]["transport_retry_count"] == 1
    assert CURRENT_REQUEST_ATTEMPTS.get() is None
