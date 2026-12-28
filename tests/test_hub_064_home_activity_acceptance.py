"""Isolated HTTP/MCP behavior for dashboard and activity operations."""

import asyncio
import json
import threading
from urllib.request import urlopen

import pytest

from local_ai_hub import http_server, mcp_server
from local_ai_hub.app import LocalAIApp
from local_ai_hub.client import HubClient


@pytest.fixture
def activity_hub(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[server]\nbind = "127.0.0.1"\nauto_start_ollama = false\n'
        f'state_dir = {json.dumps((tmp_path / "state").as_posix())}\n'
        '[ollama]\nenabled = false\n[smart_ollama]\nenabled = false\n'
        '[prewarm]\nenabled = false\n[preprocessing]\nenabled = false\n'
        'fs_watcher_enabled = false\n[code_intelligence]\nenabled = false\n'
        '[resilience]\nwatchdog_enabled = false\n'
        '[background_gpu]\nenabled = false\n'
        '[telemetry]\nenabled = true\nmode = "full"\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base, app, config
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        app.close()


def _get(base, path):
    with urlopen(base + path, timeout=10) as response:
        assert response.status == 200
        return json.load(response)


def test_http_activity_timeline_and_reports_include_recorded_operation(activity_hub):
    base, app, _ = activity_hub
    assert app.telemetry.record_system("hub064_fixture_action", success=True, duration_ms=12)
    assert app.telemetry.record(event_type="inference", action="hub064_fixture_inference", success=True, duration_ms=12)
    assert app.telemetry.flush(5)
    page = _get(base, "/api/telemetry/timeline?event_type=system&search=hub064_fixture_action")
    assert page["success"] is True
    assert len(page["timeline"]) == 1
    event = page["timeline"][0]
    assert event["action"] == "hub064_fixture_action"
    assert event["event_type"] == "system"
    assert event["success"] is True
    assert event["duration_ms"] == 12
    assert page["has_more"] is False
    metrics = _get(base, "/api/metrics?scope=process")
    assert metrics["success"] is True
    assert metrics["metrics"]["events"] >= 1
    report = _get(base, "/api/telemetry/report?scope=process")
    assert report["success"] is True
    assert report["report"]["summary"]["events"] >= 1


def test_mcp_status_projects_http_degraded_health_without_false_offline(activity_hub, monkeypatch):
    base, app, config = activity_hub
    def degraded_status(*, light, scope):
        assert light is True
        assert scope == "process"
        return {
            "success": False, "hub_online": True, "degraded": True,
            "dependency_status": {"telemetry.summary": {"degraded": True}},
        }

    monkeypatch.setattr(app, "realtime_status", degraded_status)
    monkeypatch.setattr(mcp_server.FEATURES, "status", True)
    client = HubClient(config_path=str(config), auto_start=False)
    client.base_url = base
    client._http_port = int(base.rsplit(":", 1)[1])
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    try:
        http_status = _get(base, "/api/live/status?light=1")
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_status", {"detail": "brief"}))[1]
    finally:
        client.close()
    assert http_status["hub_online"] is True
    assert result["hub_online"] is True
    assert result["success"] is False
    assert result["degraded"] is True
    assert result["dependency_status"]["telemetry.summary"]["degraded"] is True
