import sqlite3
import time
from contextlib import closing
from unittest.mock import Mock

import pytest

from local_ai_hub.telemetry import TelemetryStore
from local_ai_hub.telemetry_attempts import run_auxiliary_inference_attempt


@pytest.mark.parametrize("outcome", ["success", "predicate_failure", "exception"])
def test_auxiliary_attempt_records_monotonic_duration(monkeypatch, outcome):
    telemetry = Mock(enabled=True, mode="full")
    monkeypatch.setattr("local_ai_hub.telemetry_attempts.time.time", lambda: 123.0)
    ticks = iter([10.0, 10.25])
    monkeypatch.setattr("local_ai_hub.telemetry_attempts.time.monotonic", lambda: next(ticks))

    def operation():
        if outcome == "exception":
            raise TimeoutError()
        return "result"

    def run():
        return run_auxiliary_inference_attempt(
            telemetry, action="auxiliary.embedding", model="test-model",
            operation=operation, success_predicate=lambda _: outcome == "success",
        )

    if outcome == "exception":
        with pytest.raises(TimeoutError):
            run()
    else:
        assert run() == "result"
    telemetry.record_stage.assert_called_once_with(
        action="auxiliary.embedding", model="test-model",
        stage="auxiliary_inference_attempt", created_at=123.0, duration_ms=250.0,
        success=outcome == "success",
        error_type={"success": "", "predicate_failure": "backend_attempt_failed", "exception": "timeout"}[outcome],
    )


def test_auxiliary_attempt_persists_measured_duration(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        result = run_auxiliary_inference_attempt(
            store, action="auxiliary.embedding", model="test-model",
            operation=lambda: time.sleep(0.01),
        )
        assert result is None
        assert store.flush(5)
        path = store.path
    finally:
        store.close()
    with closing(sqlite3.connect(path)) as con:
        rows = con.execute(
            "SELECT duration_measured, duration_ms FROM events "
            "WHERE stage = ? AND action = ?",
            ("auxiliary_inference_attempt", "auxiliary.embedding"),
        ).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == 1
    assert rows[0][1] > 0
