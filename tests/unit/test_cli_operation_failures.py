from __future__ import annotations

import json
import sys

from local_ai_hub.client import HubClient
from tools import hubctl


def _client_with_response(monkeypatch, *, online: bool, response: dict[str, object] | None = None):
    client = object.__new__(HubClient)
    client.max_request_timeout = 5.0
    client.auto_start = False
    client.agent = "test"
    client._inprocess_transport = None
    client._online = lambda timeout=2.0: online
    client._request_scope = lambda path, payload: None
    client._terminal_preflight = lambda path, payload: None
    if response is not None:
        body = json.dumps(response).encode("utf-8")
        client._open = lambda *args, **kwargs: body
    monkeypatch.setattr(hubctl, "HubClient", lambda **kwargs: client)
    return client


def test_hubctl_mode_reports_unavailable_backend(monkeypatch, capsys):
    _client_with_response(monkeypatch, online=False)
    monkeypatch.setattr(sys, "argv", ["hubctl", "mode", "preprocessing"])

    result = hubctl.main()

    captured = capsys.readouterr()
    assert result == 1
    assert captured.out == ""
    assert captured.err == "Local AI Hub is offline or unreachable\n"


def test_hubctl_mode_reports_http_200_operation_failure(monkeypatch, capsys):
    client = _client_with_response(
        monkeypatch,
        online=True,
        response={"success": False, "error": "simulated operation failure"},
    )
    monkeypatch.setattr(sys, "argv", ["hubctl", "mode", "gaming"])

    result = hubctl.main()

    captured = capsys.readouterr()
    assert result == 1
    assert captured.out == ""
    assert captured.err == "mode request failed: simulated operation failure\n"
