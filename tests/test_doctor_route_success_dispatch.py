"""Loopback regression for successful POST /api/doctor dispatch."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace
from urllib.request import Request, urlopen

from local_ai_hub import http_server


def test_post_doctor_dispatches_once_when_operator_diagnostics_are_enabled(monkeypatch):
    calls = []
    expected = {"success": True, "checks": [{"name": "fixture", "status": "ok"}]}

    def run_doctor():
        calls.append(True)
        return expected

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
        with urlopen(request, timeout=5) as response:
            assert response.status == 200
            body = json.load(response)
            assert {key: body[key] for key in expected} == expected
            assert isinstance(body.get("request_id"), str) and body["request_id"]
        assert calls == [True]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
