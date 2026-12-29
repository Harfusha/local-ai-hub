from local_ai_hub import telemetry
from local_ai_hub.telemetry import TelemetryStore


def test_storage_recovery_health_and_reopen(tmp_path, monkeypatch):
    # Shorten retries only in this test process.
    monkeypatch.setattr(telemetry, "_TELEMETRY_RECOVERY_DELAYS", (0.05, 0.1))
    state = tmp_path / "temporarily-blocked"
    state.write_text("block directory creation", encoding="utf-8")
    store = TelemetryStore(state, enabled=True, allow_unavailable=True)
    try:
        assert store.realtime_summary(light=True) == {
            "enabled": False,
            "mode": "unavailable",
            "data_available": False,
            "reason": "telemetry_storage_unavailable",
        }
        state.unlink()
        assert store._recovery_thread is not None
        store._recovery_thread.join(timeout=5)
        assert not store._recovery_thread.is_alive()
        assert store.enabled and not store.storage_unavailable
        store.record_http(action="recovered", success=True)
        assert store.flush_status(5)["durable"]
        assert store.realtime_summary()["enabled"]
        assert [row["action"] for row in store.get_timeline_page()["timeline"]] == ["recovered"]
    finally:
        assert store.close()

    reopened = TelemetryStore(state, enabled=True)
    try:
        assert reopened.realtime_summary()["enabled"]
        assert [row["action"] for row in reopened.get_timeline_page()["timeline"]] == ["recovered"]
    finally:
        assert reopened.close()
