from types import SimpleNamespace
import time

from local_ai_hub.app import LocalAIApp
from local_ai_hub import app_runtime, gpu_monitor, sqlite_support


def test_database_optimization_waits_for_idle_and_skips_integrity_scan(tmp_path, monkeypatch):
    (tmp_path / "cache.sqlite").touch()
    clock = [0.0]
    ticks = iter([65.0, 130.0, 135.0])
    calls = []

    def wait(_interval):
        try:
            clock[0] = next(ticks)
            return False
        except StopIteration:
            return True

    monkeypatch.setattr(app_runtime, "time", SimpleNamespace(time=time.time, monotonic=lambda: clock[0]))
    monkeypatch.setattr(gpu_monitor, "get_system_power_status", lambda: {})
    monkeypatch.setattr(sqlite_support, "optimize_db", lambda path, **kw: calls.append((clock[0], path, kw)))
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {"resilience": {"watchdog_interval_seconds": 5, "maintenance_interval_seconds": 60},
                  "server": {"state_dir": str(tmp_path)}}
    app._shutdown = SimpleNamespace(wait=wait)
    app.recovery = SimpleNamespace(available=False, stale_seconds=900)
    app.async_jobs = SimpleNamespace(tick=lambda: None)
    app.debug_traces = SimpleNamespace(cleanup=lambda: None)
    app.scheduler = SimpleNamespace(ensure_dispatcher=lambda: None,
                                    pending_count=lambda: int(clock[0] == 65), inflight_count=lambda: 0,
                                    status=lambda: {"queued": int(clock[0] == 65)})
    app.runtime = SimpleNamespace(is_online=lambda: True)
    app.preprocessor = SimpleNamespace(apply_battery_power_policy=lambda _: None,
                                       ensure_running=lambda: None, stats=lambda: {})
    app.agent_state = None
    app.services = SimpleNamespace(fallback_count=0)
    app.logger = SimpleNamespace(debug=lambda *a: None, warning=lambda *a: None)
    app.telemetry = SimpleNamespace(record_snapshot=lambda *a: None)
    app._watchdog_loop()
    assert calls == [(130.0, tmp_path / "cache.sqlite", {
        "wal_checkpoint": False, "vacuum": False, "quick_check": False,
        "freelist_maintenance": False, "timeout_seconds": 0.1,
    })]
