from local_ai_hub.client import HubClient
from tests.test_http_route_operation_acceptance import running_http_hub
from tools.desktop import HubControl


def test_desktop_execution_routes_from_real_telemetry(request, tmp_path, monkeypatch):
    from local_ai_hub import telemetry_modes

    monkeypatch.setattr(telemetry_modes, "telemetry_mode_settings", lambda _config: ("full", True, True))
    base_url, app = request.getfixturevalue("running_http_hub")
    assert app.telemetry.record(event_type="http", route="fixture-local", task_type="review",
                                complexity="hard", model="fixture-model", agent="fixture-agent",
                                success=True, duration_ms=12)
    assert app.telemetry.record(event_type="inference", model="fixture-model", agent="fixture-agent",
                                cache_layer="fixture-cache", success=True, duration_ms=10)
    assert app.telemetry.flush(2)
    raw = app.telemetry.report(scope="process", _flush=False)
    assert "execution_routes" in raw, (app.telemetry.mode, raw.get("status"), raw.get("reason"), list(raw))
    responses = []

    def client_for_fixture(_self):
        client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
        client._http_port = int(base_url.rsplit(":", 1)[1])
        client.base_url = base_url
        original_get = client.get

        def capture(path, **kwargs):
            response = original_get(path, **kwargs)
            if path.startswith("/api/telemetry/report"):
                report = response.get("report", {})
                responses.append(([key for key in ("execution_routes", "by_model", "by_agent", "cache_layers")
                                   if isinstance(report.get(key), list)], report.get("status"), report.get("reason")))
            return response

        client.get = capture
        return client

    monkeypatch.setattr(HubControl, "_client", client_for_fixture)
    # The fixture has no external model provider. Test the real HTTP read path.
    monkeypatch.setattr(HubControl, "_reachable", staticmethod(lambda _client: True))
    for period in ("process", "window"):
        result = HubControl().read("Execution routes", period=period)["observability"]
        assert result["data_available"] is True and result["scope"] == period, (
            period, result.get("scope"), result.get("reason"), result.get("enabled"),
            result.get("degraded"), type(result.get("execution_routes")).__name__, responses)
        assert not result["stale"]
        assert any(row["route"] == "fixture-local" and row["calls"] == 1
                   for row in result["execution_routes"]), (period, result["execution_routes"])
    for view, key, field, value in (
        ("Model statistics", "by_model", "model", "fixture-model"),
        ("Agent statistics", "by_agent", "agent", "fixture-agent"),
        ("Cache layers", "cache_layers", "layer", "fixture-cache"),
    ):
        result = HubControl().read(view, period="window")["observability"]
        assert result["data_available"] is True, (view, result.get("reason"), result.get("enabled"),
                                                  type(result.get(key)).__name__, responses)
        assert any(row[field] == value for row in result[key]), (view, result[key])
