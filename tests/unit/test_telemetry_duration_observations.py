import sqlite3
from contextlib import closing

from local_ai_hub.telemetry import TelemetryStore


def test_http_history_distinguishes_unknown_and_measured_zero(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        for request_id, duration in (("missing", None), ("invalid", True), ("zero", 0), ("timed", 80)):
            store.record_http(request_id=request_id, action="/api/reason", stage="sync_completed",
                              success=True, status_code=200, duration_ms=duration)
        assert store.flush(5)
        rows = {row["request_id"]: row for row in store.recent_http(10)}
        assert rows["missing"]["duration_ms"] is None
        assert rows["invalid"]["duration_ms"] is None
        assert rows["zero"]["duration_ms"] == 0
        assert rows["timed"]["duration_ms"] == 80
        estimate = store.http_latency_estimate("/api/reason")
        assert estimate["samples"] == 2
        assert estimate["p95_duration_ms"] > 0
        store.record_http(action="/api/review/diff", stage="sync_completed", success=True, status_code=200)
        assert store.flush(5)
        assert store.http_latency_estimate("/api/review/diff")["state"] == "unknown"
    finally:
        store.close()


def test_legacy_zero_duration_is_not_migrated_as_measured(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        for duration in (0, 40):
            store.record_http(action="/api/reason", duration_ms=duration)
        assert store.flush(5)
        path = store.path
    finally:
        store.close()
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("ALTER TABLE events DROP COLUMN duration_measured")
    reopened = TelemetryStore(tmp_path, enabled=True)
    try:
        assert [row["duration_ms"] for row in reopened.recent_http(10)] == [40, None]
    finally:
        reopened.close()


def test_http_tail_does_not_invent_zero_for_missing_duration(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record_http(action="/api/reason", duration_ms=0, success=True)
        store.record_http(action="/api/reason", success=True)
        assert store.flush(5)
        row = next(item for item in store.report(days=1)["http_tail_latency"]["by_action"]
                   if item["action"] == "/api/reason")
        assert row["p95_duration_ms"] is None
        assert row["duration_measurement_complete"] is False
    finally:
        store.close()


def test_summary_excludes_missing_durations_from_observed_percentiles(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record(action="reason", event_type="inference")
        store.record(action="reason", event_type="inference", duration_ms=80)
        assert store.flush(5)
        report = store.summary(days=1)
        assert report["avg_duration_ms"] == 80
        assert report["p95_duration_ms"] == 80
        cohort = report["cohorts"]["inference"]
        assert cohort["duration_observed_events"] == 1
        assert cohort["duration_unknown_events"] == 1
    finally:
        store.close()


def test_http_tail_does_not_count_unknown_outcomes_as_failures(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        for success in (None, False, True):
            store.record_http(action="/api/reason", duration_ms=10, success=success)
        assert store.flush(5)
        row = next(item for item in store.report(days=1)["http_tail_latency"]["by_action"]
                   if item["action"] == "/api/reason")
        assert row["outcomes_observed"] == 2
        assert row["outcomes_unknown"] == 1
        assert row["failures"] == 1
        assert row["failure_rate"] == 0.5
    finally:
        store.close()


def test_realtime_summary_preserves_unknown_and_measured_zero(tmp_path, monkeypatch):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        summary = {"data_available": True, "failure_rate": None, "p50_duration_ms": None,
                   "p95_duration_ms": 0, "p99_duration_ms": 80}
        monkeypatch.setattr(store, "cached_event_report", lambda *_a, **_kw: {"summary": summary})
        result = store.realtime_summary(scope="window")
        assert result["failure_rate"] is None
        assert result["p50_duration_ms"] is None
        assert result["p95_duration_ms"] == 0
        assert result["p99_duration_ms"] == 80
    finally:
        store.close()
