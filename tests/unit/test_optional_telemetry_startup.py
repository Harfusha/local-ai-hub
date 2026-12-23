from local_ai_hub.app import LocalAIApp
from local_ai_hub import telemetry
from local_ai_hub.state_lifecycle import ensure_state_version
from local_ai_hub.telemetry import TelemetryStore


def test_telemetry_storage_failure_does_not_stop_hub(tmp_path, monkeypatch):
    state = tmp_path / "state"
    ensure_state_version(state)
    database = state / "telemetry.sqlite3"
    database.write_bytes(b"preserved telemetry")
    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nbind = "127.0.0.1"\nstate_dir = "{state.as_posix()}"\n'
        '[telemetry]\nmode = "full"\n',
        encoding="utf-8",
    )

    def unavailable(_self):
        raise RuntimeError("telemetry storage unavailable")

    monkeypatch.setattr(TelemetryStore, "_init_db_with_recovery", unavailable)
    app = LocalAIApp(str(config))
    try:
        assert app.telemetry.storage_unavailable is True
        assert app.telemetry.report()["reason"] == "telemetry_storage_unavailable"
        assert app.telemetry.realtime_summary()["mode"] == "unavailable"
        summary = app.telemetry.cached_event_report()["summary"]
        assert summary["data_available"] is False and summary["degraded"] is True
        assert app.telemetry._thread is None
        assert app.telemetry._recovery_thread is None
        assert database.read_bytes() == b"preserved telemetry"
    finally:
        app.close()


def test_transient_telemetry_failure_recovers_in_background(tmp_path, monkeypatch):
    original = TelemetryStore._init_db_with_recovery
    attempts = []

    def initialize(store):
        attempts.append(True)
        if len(attempts) == 1:
            raise OSError("temporary storage failure")
        original(store)

    monkeypatch.setattr(TelemetryStore, "_init_db_with_recovery", initialize)
    monkeypatch.setattr(telemetry, "_TELEMETRY_RECOVERY_DELAYS", (0.1,))
    store = TelemetryStore(tmp_path, enabled=True, allow_unavailable=True)
    try:
        assert store._recovery_thread is not None
        assert store.session_start(123, "test-version") == 0
        store._recovery_thread.join(timeout=5)
        assert not store._recovery_thread.is_alive()
        assert store.enabled and not store.storage_unavailable
        assert len(attempts) == 2
        assert store._current_session_id
        assert store.sessions()[0]["version"] == "test-version"
        store.record_http(action="/api/status", success=True)
        store.flush(1)
    finally:
        store.close()


def test_close_cancels_pending_telemetry_recovery(tmp_path, monkeypatch):
    attempts = []

    def unavailable(_store):
        attempts.append(True)
        raise OSError("temporary storage failure")

    monkeypatch.setattr(TelemetryStore, "_init_db_with_recovery", unavailable)
    store = TelemetryStore(tmp_path, enabled=True, allow_unavailable=True)
    store.close()
    assert attempts == [True]
    assert not store._recovery_thread.is_alive()


def test_session_registration_failure_recovers_without_duplicate_writer(tmp_path, monkeypatch):
    original = TelemetryStore._start_session
    attempts = []

    def start_session(store, *args, **kwargs):
        attempts.append(True)
        if len(attempts) == 1:
            raise OSError("temporary storage failure")
        return original(store, *args, **kwargs)

    monkeypatch.setattr(TelemetryStore, "_start_session", start_session)
    monkeypatch.setattr(telemetry, "_TELEMETRY_RECOVERY_DELAYS", (0.1,))
    store = TelemetryStore(tmp_path, enabled=True, allow_unavailable=True)
    writer = store._thread
    try:
        assert store.session_start(123, "test-version") == 0
        assert store.storage_unavailable
        store._recovery_thread.join(timeout=5)
        assert store.enabled and not store.storage_unavailable
        assert store._thread is writer
        assert store.sessions()[0]["version"] == "test-version"
        assert len(attempts) == 2
    finally:
        store.close()


def test_unavailable_writer_does_not_touch_storage_on_shutdown(tmp_path, monkeypatch):
    writer_loop = TelemetryStore._writer_loop
    monkeypatch.setattr(TelemetryStore, "_writer_loop", lambda self: None)
    store = TelemetryStore(tmp_path, enabled=True, allow_unavailable=True)
    store.storage_unavailable = True
    store.enabled = False
    store._queue.put(("event", {}))
    store._stop.set()

    def forbidden_connect():
        raise AssertionError("unavailable storage must not be opened")

    monkeypatch.setattr(store, "_connect", forbidden_connect)
    try:
        writer_loop(store)
        assert store._stats["lost_after_acceptance"] == 1
    finally:
        store.close()


def test_light_status_never_loads_historical_report(tmp_path, monkeypatch):
    store = TelemetryStore(tmp_path, enabled=True)

    def forbidden_report(*args, **kwargs):
        raise AssertionError("light status must not query historical telemetry")

    monkeypatch.setattr(store, "cached_event_report", forbidden_report)
    try:
        status = store.realtime_summary(scope="process", light=True)
        assert status["data_available"] is False
        assert status["reason"] == "historical_summary_not_loaded"
        store._report_cache[(30, "process")] = {
            "summary": {"data_available": True, "net_cloud_token_delta_est": 17}
        }
        status = store.realtime_summary(scope="process", light=True)
        assert status["data_available"] is True
        assert status["net_cloud_token_delta_est"] == 17
        assert status["stale"] is True
        with store._report_lock:
            busy = store.realtime_summary(scope="process", light=True)
        assert busy["data_available"] is False
    finally:
        store.close()
