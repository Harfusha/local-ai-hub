from types import SimpleNamespace
from unittest.mock import Mock

from local_ai_hub.telemetry_attempts import inference_attempt_callback


def test_http_redirect_is_not_a_model_attempt():
    record = Mock()
    runtime = SimpleNamespace(_supports_http_attempt_telemetry=True)
    callback = inference_attempt_callback(runtime, SimpleNamespace(record_stage=record), action="reason", model="fixture")
    callback(1.0, False, "http_redirect")
    callback(2.0, True, "")
    record.assert_called_once_with(
        action="reason", model="fixture", stage="inference_attempt",
        created_at=2.0, success=True, error_type="",
    )


def test_historical_redirects_are_excluded_from_report(tmp_path):
    from local_ai_hub.telemetry import TelemetryStore

    store = TelemetryStore(tmp_path, enabled=True, mode="full", batch_size=16, flush_interval_seconds=0.1)
    try:
        store.record_stage(stage="inference_attempt", model="fixture", action="reason",
                           success=False, error_type="http_redirect")
        store.record_stage(stage="inference_attempt", model="fixture", action="reason",
                           success=True, error_type="")
        assert store.flush(timeout=2)
        row = store.report()["by_model"][0]
        assert row["inference_attempts"] == 1
        assert row["last_attempt_status"] == "success"
    finally:
        store._stop.set()
        if store._thread:
            store._thread.join(timeout=2)
