import sqlite3
from contextlib import closing

from local_ai_hub.telemetry import TelemetryStore


def test_unmeasured_success_is_not_reported_as_failure(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        store.session_start(pid=123, version="test")
        store.record(event_type="inference", action="unknown-outcome", model="test-model", success=None)
        store.record_http(action="/api/reason", status_code=200, success=None)
        assert store.flush(10)
        # Older rows stored unknown `None` as zero while marking it unmeasured.
        with closing(sqlite3.connect(store.path)) as con, con:
            con.execute("UPDATE events SET success=0 WHERE success_measured=0")

        report = store.report(scope="process")
        summary = report["summary"]
        model = next(row for row in report["by_model"] if row["model"] == "test-model")
        assert model["failures"] == 0
        assert model["outcomes_observed"] == 0
        assert model["outcomes_unknown"] == 1
        assert summary["http"] == {
            "requests": 1,
            "failures": 0,
            "failure_rate": None,
            "outcomes_observed": 0,
            "outcomes_unknown": 1,
            "avg_ms": None,
        }
        assert summary["http_outcomes"] == {"unknown": {"events": 1, "failures": 0}}
        http_cohort = summary["cohorts"]["agent_http"]
        assert http_cohort["events"] == 1
        assert http_cohort["failures"] == 0
        assert http_cohort["failure_rate"] is None
        assert http_cohort["outcomes_observed"] == 0
        assert http_cohort["outcomes_unknown"] == 1
        assert summary["decision_grade"]["counts"]["outcomes_unknown"] == 2
        assert summary["sessions"][-1]["failures"] == 0
        assert summary["sessions"][-1]["outcomes_unknown"] == 2
        latest_http = next(row for row in store.tail(10) if row["event_type"] == "http")
        assert latest_http["success"] is None

        store.record(event_type="inference", action="known-failure", model="failed-model", success=False)
        assert store.flush(10)
        with closing(sqlite3.connect(store.path)) as con, con:
            daily = con.execute(
                "SELECT outcomes_observed,outcomes_unknown,failures_observed FROM daily_rollups "
                "WHERE action='unknown-outcome'"
            ).fetchone()
            assert daily == (0, 1, 0)
            daily_failure = con.execute(
                "SELECT outcomes_observed,outcomes_unknown,failures_observed FROM daily_rollups "
                "WHERE action='known-failure'"
            ).fetchone()
            assert daily_failure == (1, 0, 1)
            con.execute("DELETE FROM events")  # Simulate raw-event retention pruning.
            retained = con.execute(
                "SELECT outcomes_observed,outcomes_unknown,failures_observed FROM daily_rollups "
                "WHERE action='unknown-outcome'"
            ).fetchone()
            assert retained == (0, 1, 0)
        assert store.resolve_errors()["success"] is True
        with closing(sqlite3.connect(store.path)) as con:
            resolved_failure = con.execute(
                "SELECT outcomes_observed,outcomes_unknown,failures_observed FROM daily_rollups "
                "WHERE action='known-failure'"
            ).fetchone()
            preserved_unknown = con.execute(
                "SELECT outcomes_observed,outcomes_unknown,failures_observed FROM daily_rollups "
                "WHERE action='unknown-outcome'"
            ).fetchone()
        assert resolved_failure == (1, 0, 0)
        assert preserved_unknown == (0, 1, 0)
    finally:
        store.close()


def test_retry_count_distinguishes_unknown_zero_and_positive_events(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        store.record(event_type="inference", action="retry-unknown")
        store.record(event_type="inference", action="retry-zero", retry_count=0)
        store.record(event_type="inference", action="retry-positive", retry_count=2)
        assert store.flush(10)

        with closing(sqlite3.connect(store.path)) as con:
            rows = {action: (retry_count, measured) for action, retry_count, measured in con.execute(
                "SELECT action,retry_count,retry_count_measured FROM events WHERE event_type='inference'"
            )}
        assert rows == {"retry-unknown": (0, 0), "retry-zero": (0, 1), "retry-positive": (2, 1)}

        summary = store.report(scope="process")["summary"]
        assert summary["retry_count"] == 2
        assert summary["retry_count_observed_events"] == 2
        assert summary["retry_count_unknown_events"] == 1
        assert summary["cohorts"]["inference"]["retry_count"] == 2
        assert summary["cohorts"]["inference"]["retry_count_observed_events"] == 2
        assert summary["cohorts"]["inference"]["retry_count_unknown_events"] == 1
    finally:
        store.close()


def test_retry_count_migration_keeps_legacy_values_unknown(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    store.record(event_type="inference", action="legacy", retry_count=3)
    assert store.flush(10)
    store.close()

    with closing(sqlite3.connect(store.path)) as con:
        con.execute("ALTER TABLE events DROP COLUMN retry_count_measured")
        con.commit()

    reopened = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.01)
    try:
        legacy = reopened.report(scope="window")["summary"]
        assert legacy["retry_count"] is None
        assert legacy["retry_count_observed_events"] == 0
        assert legacy["retry_count_unknown_events"] == 1

        reopened.record(event_type="inference", action="observed-zero", retry_count=0)
        assert reopened.flush(10)
        current = reopened.report(scope="window")["summary"]
        assert current["retry_count"] == 0
        assert current["retry_count_observed_events"] == 1
        assert current["retry_count_unknown_events"] == 1
    finally:
        reopened.close()


def test_legacy_daily_rollups_keep_ambiguous_failures_unknown(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    store.close()
    with closing(sqlite3.connect(tmp_path / "telemetry.sqlite3")) as con, con:
        con.executemany(
            "INSERT INTO daily_rollups(day,event_type,action,agent,model,cache_layer,success,events) "
            "VALUES('2026-01-01','inference',?,'','','',?,?)",
            [("legacy-unknown", 0, 4), ("legacy-success", 1, 2)],
        )
        for column in ("outcomes_observed", "outcomes_unknown", "failures_observed"):
            con.execute(f"ALTER TABLE daily_rollups DROP COLUMN {column}")

    reopened = TelemetryStore(tmp_path, enabled=True)
    try:
        with closing(sqlite3.connect(reopened.path)) as con:
            unknown = con.execute(
                "SELECT outcomes_observed,outcomes_unknown,failures_observed FROM daily_rollups WHERE action='legacy-unknown'"
            ).fetchone()
            success = con.execute(
                "SELECT outcomes_observed,outcomes_unknown,failures_observed FROM daily_rollups WHERE action='legacy-success'"
            ).fetchone()
        assert unknown == (0, 4, 0)
        assert success == (2, 0, 0)
    finally:
        reopened.close()
