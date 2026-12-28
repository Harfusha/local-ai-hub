"""Loopback HTTP health, readiness, activity and doctor boundary checks."""

import json
import threading
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from local_ai_hub import http_server
from local_ai_hub.telemetry import TelemetryStore


@pytest.fixture
def home_server(tmp_path, monkeypatch):
    telemetry = TelemetryStore(tmp_path / "telemetry", enabled=True)
    app = SimpleNamespace(
        config={"security": {}, "monitoring": {"live_max_batch": 10}},
        telemetry=telemetry,
        debug_traces=SimpleNamespace(enabled=True),
        recovery=SimpleNamespace(available=True),
        services=SimpleNamespace(run_doctor=lambda: {
            "success": True, "checks": [{"name": "fixture", "status": "degraded"}],
        }),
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
        yield f"http://127.0.0.1:{server.server_address[1]}", app
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        telemetry.close()


def _read(base, path):
    try:
        response = urlopen(base + path, timeout=5)
    except HTTPError as exc:
        response = exc
    with response:
        return response.status, json.load(response)


def test_health_and_readiness_distinguish_online_from_ready(home_server):
    base, app = home_server
    status, health = _read(base, "/health")
    assert status == 200 and health["hub_online"] is True
    status, ready = _read(base, "/ready")
    assert status == 200 and ready["ready"] is True
    assert ready["install_id"] == "fixture-install"
    app.recovery.available = False
    status, unavailable = _read(base, "/ready")
    assert status == 503 and unavailable["ready"] is False
    assert unavailable["reason"] == "recovery_journal_unavailable"
    assert unavailable["retryable"] is False
    assert _read(base, "/health")[1]["hub_online"] is True


def test_live_activity_returns_recorded_event_and_rejects_conflicting_cursors(home_server):
    base, app = home_server
    app.telemetry.record_system("home_fixture_event", success=True, duration_ms=7)
    assert app.telemetry.flush(5)
    status, page = _read(base, "/api/live?limit=10&compact=0")
    assert status == 200
    assert any(event.get("action") == "home_fixture_event" for event in page["events"])
    status, invalid = _read(base, "/api/live?after=1&before=2")
    assert status == 400 and invalid["error"] == "Invalid activity cursor"


def test_doctor_returns_service_checks(home_server):
    base, _ = home_server
    status, body = _read(base, "/api/doctor")
    assert status == 200
    assert body["checks"] == [{"name": "fixture", "status": "degraded"}]
