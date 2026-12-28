from local_ai_hub.telemetry import TelemetryStore


def test_minimal_reset_clears_counters_without_creating_database(tmp_path):
    store = TelemetryStore(tmp_path, mode="minimal")
    try:
        store.record_http(action="/api/status")
        store.record(event_type="inference", input_tokens=12, output_tokens=3)
        store.record_error(component="http", operation="get", error=ValueError("test"))
        assert store.reset() is True
        summary = store.summary()
        assert summary["requests_total"] == 0
        assert summary["events"] == 0
        assert summary["errors_total"] == 0
        assert summary["total_tokens"] == 0
        assert not store.path.exists()
    finally:
        store.close()
