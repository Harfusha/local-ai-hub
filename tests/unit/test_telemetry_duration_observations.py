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
        assert report["duration_observed_events"] == 1
        assert report["duration_unknown_events"] == 1
        assert report["p95_duration_ms"] == 80
        cohort = report["cohorts"]["inference"]
        assert cohort["duration_observed_events"] == 1
        assert cohort["duration_unknown_events"] == 1
    finally:
        store.close()


def test_cache_layer_average_distinguishes_missing_and_measured_zero_duration(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record(action="reason", event_type="inference", cache_layer="shared")
        store.record(action="reason", event_type="inference", cache_layer="shared", duration_ms=0)
        store.record(action="reason", event_type="inference", cache_layer="shared", duration_ms=80)
        assert store.flush(5)

        layer = store.report(days=1)["cache_layers"][0]

        assert layer["calls"] == 3
        assert layer["duration_observed_events"] == 2
        assert layer["duration_unknown_events"] == 1
        assert layer["avg_ms"] == 40.0
    finally:
        store.close()


def test_report_execution_route_duration_exposes_observed_and_unknown_counts(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record_http(action="/api/reason", route="local", agent="fixture-agent", duration_ms=None, queue_wait_ms=None)
        store.record_http(action="/api/reason", route="local", agent="fixture-agent", duration_ms=0, queue_wait_ms=0)
        store.record_http(action="/api/reason", route="local", agent="fixture-agent", duration_ms=80, queue_wait_ms=10)
        store.record(action="reason", event_type="inference", model="fixture-model", duration_ms=None, queue_wait_ms=None)
        store.record(action="reason", event_type="inference", model="fixture-model", duration_ms=0, queue_wait_ms=0)
        store.record(action="reason", event_type="inference", model="fixture-model", duration_ms=80, queue_wait_ms=10)
        assert store.flush(5)

        report = store.report(days=1)
        route = report["execution_routes"][0]
        operation = next(row for row in report["by_operation"] if row["action"] == "/api/reason")
        agent = next(row for row in report["by_agent"] if row["agent"] == "fixture-agent")
        model = next(row for row in report["by_model"] if row["model"] == "fixture-model")
        action = next(row for row in report["summary"]["by_action"] if row["action"] == "reason")

        assert route["calls"] == 3
        assert route["duration_observed_events"] == 2
        assert route["duration_unknown_events"] == 1
        assert route["avg_ms"] == 40.0
        assert operation["duration_observed_events"] == 2
        assert operation["duration_unknown_events"] == 1
        assert operation["avg_ms"] == 40.0
        for aggregate in (agent, model, action):
            assert aggregate["duration_observed_events"] == 2
            assert aggregate["duration_unknown_events"] == 1
            assert aggregate["avg_ms"] == 40.0
        assert operation["queue_wait_observed_events"] == 2
        assert operation["queue_wait_unknown_events"] == 1
        assert operation["avg_queue_wait_ms"] == 5.0
        assert report["summary"]["queue_wait_observed_events"] == 2
        assert report["summary"]["queue_wait_unknown_events"] == 1
        assert report["summary"]["avg_queue_wait_ms"] == 5.0
    finally:
        store.close()


def test_queue_age_summary_distinguishes_zero_unknown_and_bounded_sample(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record(action="reason", queue_age_ms=0)
        store.record(action="reason", queue_age_ms=None)
        store.record(action="reason", queue_age_ms=40)
        assert store.flush(5)

        queue = store.summary(days=1)["decision_grade"]["queue"]

        assert queue["events"] == 2
        assert queue["observed_events"] == 2
        assert queue["unknown_events"] == 1
        assert queue["sampled_events"] == 2
        assert queue["sample_limit"] == 1000
        assert queue["sample_truncated"] is False
        assert queue["avg_age_ms"] == 20.0
        assert queue["p95_age_ms"] == 40.0
    finally:
        store.close()


def test_queue_age_summary_reports_unknown_when_no_age_was_observed(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record(action="reason", queue_age_ms=None)
        assert store.flush(5)

        queue = store.summary(days=1)["decision_grade"]["queue"]

        assert queue["events"] == 0
        assert queue["observed_events"] == 0
        assert queue["unknown_events"] == 1
        assert queue["sampled_events"] == 0
        assert queue["avg_age_ms"] is None
        assert queue["p95_age_ms"] is None
        assert queue["max_age_ms"] is None
        assert queue["avg_queue_age_ms"] is None
        assert queue["p95_queue_age_ms"] is None
        assert queue["max_queue_age_ms"] is None
    finally:
        store.close()


def test_queue_age_unknown_counts_only_request_events(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record(action="cache_decision", event_type="stage", queue_age_ms=100)
        store.record_http(action="/api/reason", queue_age_ms=None)
        assert store.flush(5)

        queue = store.summary(days=1)["decision_grade"]["queue"]

        assert queue["observed_events"] == 0
        assert queue["unknown_events"] == 1
        assert queue["sampled_events"] == 0
        assert queue["avg_age_ms"] is None
    finally:
        store.close()


def test_legacy_queue_age_migration_does_not_invent_measured_zero(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record(action="reason", queue_age_ms=0)
        store.record(action="reason", queue_age_ms=40)
        assert store.flush(5)
        path = store.path
    finally:
        store.close()

    with closing(sqlite3.connect(path)) as con, con:
        con.execute("ALTER TABLE events DROP COLUMN queue_age_measured")

    reopened = TelemetryStore(tmp_path, enabled=True)
    try:
        queue = reopened.summary(days=1)["decision_grade"]["queue"]
        assert queue["observed_events"] == 1
        assert queue["unknown_events"] == 1
        assert queue["avg_age_ms"] == 40.0
    finally:
        reopened.close()


def test_queue_age_summary_marks_limited_recent_sample(tmp_path):
    store = TelemetryStore(tmp_path, enabled=False)
    store._init_db()
    with closing(store._connect()) as con, con:
        con.executemany(
            "INSERT INTO events(created_at, queue_age_ms, queue_age_measured) VALUES(?, ?, 1)",
            [(1000.0 + index, float(index % 10)) for index in range(1001)],
        )
        queue = store._decision_grade(con, 999.0)["queue"]

    assert queue["events"] == 1000
    assert queue["observed_events"] == 1001
    assert queue["unknown_events"] == 0
    assert queue["sampled_events"] == 1000
    assert queue["sample_limit"] == 1000
    assert queue["sample_truncated"] is True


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
