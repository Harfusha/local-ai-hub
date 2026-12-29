"""Loopback regression for POST /api/doctor service failures."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from local_ai_hub import http_server


def test_post_doctor_maps_service_exception_to_typed_internal_error(monkeypatch):
    calls = []
    private_message = "private doctor failure details"

    def run_doctor():
        calls.append(True)
        raise RuntimeError(private_message)

    app = SimpleNamespace(
        config={},
        debug_traces=SimpleNamespace(enabled=True),
        services=SimpleNamespace(run_doctor=run_doctor),
        telemetry=None,
        recovery=SimpleNamespace(available=True),
        _closed=False,
        runtime_install_id="fixture-install",
        runtime_source_sha256="fixture-source",
    )
    for component in http_server.READINESS_COMPONENTS:
        if not hasattr(app, component):
            setattr(app, component, object())
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/doctor",
            data=b"{}",
            headers={"Content-Type": "application/json"},
        )
        with pytest.raises(HTTPError) as failure:
            urlopen(request, timeout=5)
        with failure.value as response:
            assert response.code == 500
            body = json.load(response)
        assert body["success"] is False
        assert body["error"] == "internal server error"
        assert body["error_code"] == "internal_error"
        assert body["terminal"] is True
        assert body["retryable"] is False
        assert private_message not in json.dumps(body)
        assert calls == [True]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
