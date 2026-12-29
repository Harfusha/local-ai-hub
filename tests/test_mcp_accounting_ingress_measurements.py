from contextlib import closing
import json
from urllib import request

import pytest

from local_ai_hub.telemetry import TelemetryStore
from tests.test_http_route_operation_acceptance import running_http_hub


@pytest.mark.parametrize(
    ("measurements", "expected"),
    [
        ({"duration_ms": 0, "retry_count": 0}, (0, 1, 0, 1)),
        ({"duration_ms": 125.5, "retry_count": 2}, (125.5, 1, 2, 1)),
        ({}, (0, 0, 0, 0)),
        ({"duration_ms": -1, "retry_count": -1}, (0, 0, 0, 0)),
        ({"duration_ms": float("nan"), "retry_count": True}, (0, 0, 0, 0)),
        ({"duration_ms": "12", "retry_count": 2**31}, (0, 0, 0, 0)),
        ({"duration_ms": 12, "duration_measured": False, "retry_count": 1,
          "retry_count_measured": False}, (0, 0, 0, 0)),
    ],
)
def test_tool_accounting_measurements_roundtrip(tmp_path, measurements, expected):
    store = TelemetryStore(tmp_path, enabled=True, flush_interval_seconds=0.01)
    try:
        assert store.record_tool_accounting({"tool": "local_ai_repo", "operation": "search", **measurements})
        assert store.flush(5)
        with closing(store._connect()) as con:
            row = con.execute(
                "SELECT duration_ms, duration_measured, retry_count, retry_count_measured "
                "FROM events WHERE event_type='tool_accounting'"
            ).fetchone()
        assert row == expected
    finally:
        store.close()


def test_http_and_mcp_durations_remain_separate(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True, flush_interval_seconds=0.01)
    try:
        store.record_http(action="/api/search", duration_ms=90)
        assert store.record_tool_accounting({"tool": "local_ai_repo", "operation": "search", "duration_ms": 130})
        assert store.flush(5)
        with closing(store._connect()) as con:
            rows = dict(con.execute(
                "SELECT event_type, duration_ms FROM events WHERE event_type IN ('http','tool_accounting')"
            ))
        assert rows == {"http": 90, "tool_accounting": 130}
    finally:
        store.close()


def test_http_tool_accounting_ingress_persists_measurements(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    store = TelemetryStore(tmp_path / "ingress-telemetry", enabled=True, mode="full", flush_interval_seconds=0.01)
    monkeypatch.setattr(app, "telemetry", store)
    payload = {"events": [{"tool": "local_ai_repo", "operation": "search",
                            "duration_ms": 217.25, "retry_count": 1}]}
    post = request.Request(
        base_url + "/api/telemetry/tool-accounting",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with request.urlopen(post, timeout=15) as response:
            receipt = json.load(response)
        assert receipt["accepted"] == 1 and receipt["rejected"] == 0
        assert store.flush(5)
        with closing(store._connect()) as con:
            row = con.execute(
                "SELECT duration_ms, duration_measured, retry_count, retry_count_measured "
                "FROM events WHERE event_type='tool_accounting' AND action='local_ai_repo'"
            ).fetchone()
        assert row == (217.25, 1, 1, 1)
    finally:
        store.close()
