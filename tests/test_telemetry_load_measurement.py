from local_ai_hub.opencode_gateway import openai_sse, to_openai_completion
from local_ai_hub.telemetry import TelemetryStore


def test_load_duration_distinguishes_unknown_zero_and_measured(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record(action="generate", model="unknown", success=True)
        assert store.flush(5)
        assert store.summary()["avg_model_load_duration_ms"] is None
        assert store.summary()["model_load_duration_observed_events"] == 0
        assert store.summary()["model_load_duration_unknown_events"] == 1
        for value in (None, 0, 20):
            store.record(action="generate", model="fixture", success=True, load_duration_ms=value)
        assert store.flush(5)
        assert store.summary()["avg_model_load_duration_ms"] == 10
        models = {row["model"]: row for row in store.report()["by_model"]}
        assert models["fixture"]["avg_load_ms"] == 10
        assert models["fixture"]["load_duration_observed_events"] == 2
        assert models["fixture"]["load_duration_unknown_events"] == 1
        assert models["unknown"]["avg_load_ms"] is None
    finally:
        store.close()


def test_unknown_backend_usage_is_not_reported_as_zero():
    completion = to_openai_completion({"done": True, "model": "fixture",
                                      "message": {"role": "assistant", "content": "fixture"}}, request_id="test")
    assert completion["usage"] is None
    assert b'"usage":null' in list(openai_sse(completion, include_usage=True))[-2]


def test_queue_average_excludes_unobserved_events(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record(action="generate", success=True)
        assert store.flush(5)
        assert store.summary()["avg_queue_wait_ms"] is None
        for value in (0, 1000):
            store.record(action="generate", success=True, queue_wait_ms=value)
        assert store.flush(5)
        assert store.summary()["avg_queue_wait_ms"] == 500
        report = store.report()
        operation = next(row for row in report["by_operation"] if row["action"] == "generate")
        assert operation["avg_queue_wait_ms"] == 500
    finally:
        store.close()
