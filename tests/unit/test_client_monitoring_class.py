from __future__ import annotations

import json

import pytest

from local_ai_hub.client import HubClient
from local_ai_hub.http_route_registry import (
    DESKTOP_MONITOR_REQUEST_HEADER,
    DESKTOP_MONITOR_REQUEST_VALUE,
)


@pytest.mark.parametrize(
    ("path", "desktop_monitor", "marked"),
    [
        ("/api/models/resident", False, False),
        ("/api/models/resident", True, True),
        ("/api/search", True, False),
    ],
)
def test_get_client_marks_only_explicit_monitoring_requests(
    path: str, desktop_monitor: bool, marked: bool,
) -> None:
    client = HubClient.__new__(HubClient)
    client.max_request_timeout = 30.0
    client.auto_start = False
    client.agent = "test"
    client._inprocess_transport = None
    client._request_scope = lambda *_args, **_kwargs: None
    client._singleflight = lambda _key, _timeout, operation, **_kwargs: operation()
    captured: list[dict[str, str]] = []

    def open_request(_method, _path, _body, headers, _timeout, **_kwargs):
        captured.append(dict(headers))
        return json.dumps({"success": True}).encode()

    client._open = open_request

    assert client.get(path, desktop_monitor=desktop_monitor)["success"] is True
    assert len(captured) == 1
    if marked:
        assert captured[0][DESKTOP_MONITOR_REQUEST_HEADER] == DESKTOP_MONITOR_REQUEST_VALUE
    else:
        assert DESKTOP_MONITOR_REQUEST_HEADER not in captured[0]
