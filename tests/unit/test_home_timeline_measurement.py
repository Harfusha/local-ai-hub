from local_ai_hub.telemetry import TelemetryStore


def test_timeline_preserves_unmeasured_and_zero_duration(tmp_path):
    store = TelemetryStore(tmp_path / "telemetry", enabled=True, flush_interval_seconds=0.05)
    try:
        store.record_http(action="unmeasured", success=True)
        store.record_http(action="zero", success=True, duration_ms=0)
        assert store.flush(10)
        page = store.get_timeline_page(limit=10)
        durations = {row["action"]: row["duration_ms"] for row in page["timeline"]}
        assert durations == {"unmeasured": None, "zero": 0.0}
    finally:
        store.close()
