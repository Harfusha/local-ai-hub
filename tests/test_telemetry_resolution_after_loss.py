from local_ai_hub.telemetry import TelemetryStore


def test_resolution_drains_even_after_historical_loss(tmp_path):
    store = TelemetryStore(tmp_path, flush_interval_seconds=0.05)
    try:
        store.record_error("test", "operation", RuntimeError("failure"))
        assert store.flush(timeout=3)
        # A previous lost event cannot be made durable by a later flush.
        with store._stats_lock:
            store._stats["lost_after_acceptance"] = 1
        assert store.flush_status(timeout=1)["drained"]
        assert not store.flush(timeout=1)
        result = store.resolve_errors(timeout_seconds=2)
        assert result["success"]
        assert result["cleared_errors"] == 1
        assert not store.flush(timeout=1)
    finally:
        store.close()
