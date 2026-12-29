from types import SimpleNamespace
import json
import logging
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from local_ai_hub import http_server
from local_ai_hub.telemetry import TelemetryStore
from local_ai_hub.telemetry_queries import TelemetryQueryMixin


@pytest.mark.parametrize("field", ["latency_budget_ms", "max_queue_age_ms"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf"), -1, True, "invalid"])
def test_invalid_delivery_budget_rejected(monkeypatch, field, value):
    def unexpected_history(_path):
        pytest.fail("invalid budgets must be rejected before reading history")

    app = SimpleNamespace(telemetry=SimpleNamespace(http_latency_estimate=unexpected_history), config={})
    monkeypatch.setattr(http_server, "APP", app)
    handler = object.__new__(http_server.Handler)
    status, result = handler._async_delivery(
        "/api/reason", {"problem": "Synthetic reason", "delivery": "auto", "latency_budget_ms": 100, field: value}
    )
    assert status == 400
    assert result["terminal"] is True and result["retryable"] is False
    assert field in result["error"]


def test_invalid_delivery_budget_over_tcp(monkeypatch, tmp_path):
    def unexpected_history(_path):
        pytest.fail("invalid budgets must be rejected before reading history")

    telemetry = SimpleNamespace(http_latency_estimate=unexpected_history,
                                record_live=lambda **kw: None, record_http=lambda **kw: None,
                                record_error=lambda **kw: None)
    app = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}}, recovery=None,
                          telemetry=telemetry, logger=logging.getLogger(__name__))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server.Handler, "_claim_recovery", lambda *_: True)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        for field in ("latency_budget_ms", "max_queue_age_ms"):
            req = Request(base + "/api/reason", method="POST",
                          data=json.dumps({"problem": "test", "delivery": "auto",
                                           "latency_budget_ms": 100, field: float("nan")}).encode(),
                          headers={"Content-Type": "application/json", "Origin": base})
            with pytest.raises(HTTPError) as caught:
                urlopen(req, timeout=5)
            with caught.value as response:
                body = json.load(response)
                assert response.code == 400 and body["terminal"] is True
                assert field in body["error"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize(
    ("payload", "expected_status"),
    [
        ({}, None),
        ({"delivery": "sync"}, None),
        ({"delivery": "auto", "latency_budget_ms": 0}, None),
        ({"delivery": "async"}, 200),
        ({"delivery": "invalid"}, 400),
    ],
)
def test_delivery_without_automatic_latency_budget_does_not_read_history(monkeypatch, payload, expected_status):
    def unexpected_history(_path):
        raise AssertionError("this delivery choice does not require latency history")

    app = SimpleNamespace(
        telemetry=SimpleNamespace(http_latency_estimate=unexpected_history),
        async_jobs=SimpleNamespace(submit=lambda *_args: {"success": True, "job_id": "job-test"}),
        config={},
    )
    monkeypatch.setattr(http_server, "APP", app)
    handler = object.__new__(http_server.Handler)
    result = handler._async_delivery("/api/reason", {"problem": "Synthetic reason", **payload})
    assert (result[0] if result is not None else None) == expected_status


def test_latency_history_is_read_only_and_never_drains_writer(tmp_path, monkeypatch):
    store = TelemetryStore(tmp_path / "telemetry")
    try:
        store.record_http(action="/api/reason", duration_ms=25, stage="sync_completed",
                          success=True, status_code=200)
        assert store.flush(1)
        monkeypatch.setattr(store, "flush", lambda *_args: pytest.fail("history must not drain writer"))
        assert store.http_latency_estimate("/api/reason")["samples"] == 1
        empty = store.http_latency_estimate("/api/other")
        assert empty["state"] == "empty" and empty["p95_duration_ms"] is None
    finally:
        store.close()


def test_latency_estimate_keeps_unmeasured_success_unknown(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        store.record_http(
            action="/api/reason", duration_ms=25, stage="sync_completed",
            success=None, status_code=200,
        )
        assert store.flush(1)
        assert store.http_latency_estimate("/api/reason") == {
            "samples": 0, "p95_duration_ms": None, "p99_duration_ms": None, "state": "unknown",
        }
    finally:
        store.close()


def test_missing_history_is_unavailable_without_creating_database(tmp_path):
    class MissingHistory(TelemetryQueryMixin):
        enabled = True
        mode = "full"
        path = tmp_path / "missing.sqlite3"

    estimate = MissingHistory().http_latency_estimate("/api/reason")
    assert estimate["state"] == "unavailable" and estimate["samples"] is None
    assert not MissingHistory.path.exists()
    MissingHistory.enabled = False
    assert MissingHistory().http_latency_estimate("/api/reason")["state"] == "disabled"
