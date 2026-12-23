from local_ai_hub.telemetry import TelemetryStore


def test_live_inference_count_tracks_eviction_and_reset(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True, live_buffer_size=100, flush_interval_seconds=0.05)
    # Exercise the in-memory window without a concurrent SQLite writer.
    store._stop.set()
    if store._thread:
        store._thread.join(timeout=10)
        assert not store._thread.is_alive()
    try:
        for i in range(135):
            store._publish_live("fixture", {"event_type": "inference" if i % 3 == 0 else "http"})
            if i in (0, 99, 100, 134):
                expected = sum(j % 3 == 0 for j in range(max(0, i - 99), i + 1))
                summary = store.realtime_summary(light=True)
                assert summary["live_inference_events"] == expected
                assert summary["window_events"] == min(i + 1, 100)
        assert store.reset()
        assert store.realtime_summary(light=True)["live_inference_events"] == 0
        store._publish_live("fixture", {"event_type": "inference"})
        assert store.realtime_summary(light=True)["live_inference_events"] == 1
    finally:
        store.close()
