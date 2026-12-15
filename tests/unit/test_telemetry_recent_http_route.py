from __future__ import annotations

from local_ai_hub.telemetry import TelemetryStore


def test_recent_http_exposes_only_the_stored_sanitized_route(tmp_path) -> None:
    store = TelemetryStore(tmp_path / "telemetry", enabled=True)
    try:
        store.record_http(
            request_id="registered-route",
            action="/api/reason?caller=private",
            route="/api/reason?token=private",
            status_code=200,
            success=True,
        )
        store.record_http(
            request_id="unregistered-route",
            action="/api/agent-state/tasks",
            route="/private/unknown/path?token=secret",
            status_code=200,
            success=True,
        )
        store.record_http(
            request_id="route-unavailable",
            action="/api/agent-state/tasks",
            status_code=200,
            success=True,
        )
        assert store.flush(5)

        rows = {row["request_id"]: row for row in store.recent_http(10)}
    finally:
        store.close()

    assert rows["registered-route"]["route"] == "/api/reason"
    assert rows["unregistered-route"]["route"] == "<path>"
    assert rows["route-unavailable"]["route"] is None
    assert "token=private" not in str(rows)
    assert "secret" not in str(rows)
