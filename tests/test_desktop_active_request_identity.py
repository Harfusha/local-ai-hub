"""The desktop can correlate an active request with its exact retained trace."""
from __future__ import annotations

import time

import pytest

from local_ai_hub.debug_traces import DebugTraceStore
from local_ai_hub.telemetry import TelemetryStore


@pytest.fixture
def telemetry(tmp_path, monkeypatch):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True)
    # The contract under test is the live projection, independent of historical
    # SQLite aggregates and their refresh interval.
    monkeypatch.setattr(store, "telemetry_report", lambda *args, **kwargs: {"summary": {}})
    try:
        yield store
    finally:
        store.close()


def test_active_request_identity_matches_exact_trace_with_a_shared_display_prefix(telemetry, tmp_path):
    request_ids = ["0123456789ab00000000000000000001", "0123456789ab00000000000000000002"]
    traces = DebugTraceStore({
        "server": {"state_dir": str(tmp_path / "traces")},
        "telemetry": {"mode": "full"},
    })
    trace_ids = {}
    for request_id in request_ids:
        telemetry.record_live(
            event_type="request_start", request_id=request_id,
            action="/api/reason", agent="codex", created_at=time.time() - 5,
        )
        trace_ids[request_id] = traces.start(kind="api_request", request_id=request_id, action="/api/reason")

    active = telemetry.realtime_summary()["active_requests"]
    assert {row["request_id"] for row in active} == set(request_ids)
    for row in active:
        assert row["age_ms"] >= 5_000
        assert "duration_ms" not in row  # Age is not a completed latency measurement.
        matches = traces.list(request_id=row["request_id"])
        assert matches["total"] == 1
        assert matches["items"][0]["trace_id"] == trace_ids[row["request_id"]]


def test_finishing_one_shared_prefix_request_keeps_the_other_active(telemetry):
    first = "0123456789ab00000000000000000001"
    second = "0123456789ab00000000000000000002"
    for request_id in [first, second]:
        telemetry.record_live(event_type="request_start", request_id=request_id, action="/api/reason")
    telemetry.record_http(request_id=first, action="/api/reason", success=True)
    active = telemetry.realtime_summary()["active_requests"]
    assert [row["request_id"] for row in active] == [second]


def test_active_request_count_is_total_while_records_remain_bounded(telemetry):
    now = time.time()
    for index in range(30):
        telemetry.record_live(
            event_type="request_start", request_id=f"request_{index:024d}",
            action="/api/reason", created_at=now - index,
        )
    projected = telemetry.realtime_summary(scope="window")
    assert projected["active_request_count"] == 30
    assert len(projected["active_requests"]) == 24
    assert projected["active_requests"][0]["request_id"] == "request_000000000000000000000029"
    assert projected["active_requests"][-1]["request_id"] == "request_000000000000000000000006"

    first_page = telemetry.active_request_page(offset=0, limit=24)
    second_page = telemetry.active_request_page(offset=24, limit=24)
    assert first_page["active_request_count"] == second_page["active_request_count"] == 30
    assert len(first_page["active_requests"]) == 24
    assert len(second_page["active_requests"]) == 6
    assert first_page["active_requests_has_more"] is True
    assert second_page["active_requests_has_more"] is False
    assert not ({row["request_id"] for row in first_page["active_requests"]}
                & {row["request_id"] for row in second_page["active_requests"]})


def test_active_request_count_survives_live_feed_eviction(tmp_path, monkeypatch):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, live_buffer_size=100)
    monkeypatch.setattr(store, "telemetry_report", lambda *args, **kwargs: {"summary": {}})
    try:
        request_id = "still-running-request"
        store.record_live(event_type="request_start", request_id=request_id, action="/api/reason")
        for index in range(120):
            store.record_live(event_type="other", request_id=f"unrelated-{index}")

        projected = store.realtime_summary(scope="window")
        assert projected["active_request_count"] == 1
        assert [row["request_id"] for row in projected["active_requests"]] == [request_id]

        store.record_live(event_type="http", request_id=request_id, action="/api/reason")
        projected = store.realtime_summary(scope="window")
        assert projected["active_request_count"] == 0
        assert projected["active_requests"] == []
    finally:
        store.close()


def test_dropped_completion_still_clears_active_request(telemetry, monkeypatch):
    request_id = "completion-not-persisted"
    telemetry.record_live(event_type="request_start", request_id=request_id, action="/api/reason")
    monkeypatch.setattr(telemetry, "_enqueue", lambda *_args, **_kwargs: False)

    telemetry.record_http(request_id=request_id, action="/api/reason")

    projected = telemetry.realtime_summary(scope="window")
    assert projected["active_request_count"] == 0
    assert projected["active_requests"] == []
