from types import SimpleNamespace
import time

import pytest

from local_ai_hub.app import LocalAIApp
from local_ai_hub import app_runtime, gpu_monitor


@pytest.mark.parametrize("available", [True, False])
@pytest.mark.parametrize("telemetry_enabled", [True, False])
def test_recovery_sweep_does_not_block_other_watchdog_work(tmp_path, monkeypatch, available, telemetry_enabled):
    clock = [0.0]
    ticks = iter([5.0, 10.0, 65.0, 70.0])
    sweeps, dispatches, status_reads = [], [], []

    def wait(_interval):
        try:
            clock[0] = next(ticks)
            return False
        except StopIteration:
            return True

    def sweep():
        sweeps.append(clock[0])
        raise OSError("journal unavailable")

    monkeypatch.setattr(app_runtime, "time", SimpleNamespace(time=time.time, monotonic=lambda: clock[0]))
    monkeypatch.setattr(gpu_monitor, "get_system_power_status", lambda: {})
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {"resilience": {"watchdog_interval_seconds": 5},
                  "server": {"state_dir": str(tmp_path)}}
    app._shutdown = SimpleNamespace(wait=wait)
    app.recovery = SimpleNamespace(available=available, stale_seconds=900, mark_abandoned=sweep)
    app.async_jobs = SimpleNamespace(tick=lambda: None)
    app.debug_traces = SimpleNamespace(cleanup=lambda: None)
    app.scheduler = SimpleNamespace(ensure_dispatcher=lambda: dispatches.append(clock[0]),
                                    pending_count=lambda: 0, inflight_count=lambda: 0,
                                    status=lambda: status_reads.append(clock[0]) or {})
    app.preprocessor = SimpleNamespace(apply_battery_power_policy=lambda _: None,
                                       ensure_running=lambda: None, stats=lambda: {})
    app.agent_state = None
    app.services = SimpleNamespace(fallback_count=0)
    app.logger = SimpleNamespace(debug=lambda *a: None, warning=lambda *a: None)
    app.telemetry = SimpleNamespace(enabled=telemetry_enabled, record_snapshot=lambda *a: None,
                                    record_error=lambda *a, **k: pytest.fail("unexpected watchdog failure"))
    app._watchdog_loop()
    assert dispatches == [5, 10, 65, 70]
    assert sweeps == ([5, 65] if available else [])
    assert status_reads == ([65] if telemetry_enabled else [])


def test_watchdog_independent_steps_survive_subsystem_failures(tmp_path, monkeypatch):
    calls = []

    def fail():
        raise OSError("unavailable")

    shutdown = iter([False, True])
    monkeypatch.setattr(gpu_monitor, "get_system_power_status", fail)
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {"resilience": {"watchdog_interval_seconds": 5},
                  "server": {"state_dir": str(tmp_path)}}
    app._shutdown = SimpleNamespace(wait=lambda _interval: next(shutdown))
    app.recovery = SimpleNamespace(available=False, stale_seconds=900)
    app.async_jobs = SimpleNamespace(tick=fail)
    app.debug_traces = SimpleNamespace(cleanup=fail)
    app.scheduler = SimpleNamespace(ensure_dispatcher=lambda: calls.append("dispatch"),
                                    pending_count=lambda: 1, inflight_count=lambda: 0)
    app.runtime = SimpleNamespace(is_online=lambda: False, ensure_running=lambda: calls.append("runtime"))
    app.preprocessor = SimpleNamespace(enabled=True, apply_battery_power_policy=lambda _value: None,
                                       ensure_running=lambda: calls.append("preprocessor"))
    app.agent_state = None
    app.telemetry = SimpleNamespace(enabled=False)
    app.logger = SimpleNamespace(debug=lambda *args: None,
                                 warning=lambda *args: pytest.fail("unexpected watchdog failure"))
    app._watchdog_loop()
    assert calls == ["dispatch", "preprocessor", "runtime"]


def test_disabled_preprocessor_does_not_probe_power(tmp_path, monkeypatch):
    shutdown = iter([False, True])
    monkeypatch.setattr(gpu_monitor, "get_system_power_status",
                        lambda: pytest.fail("disabled preprocessing needs no power probe"))
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {"resilience": {"watchdog_interval_seconds": 5},
                  "server": {"state_dir": str(tmp_path)}}
    app._shutdown = SimpleNamespace(wait=lambda _interval: next(shutdown))
    app.recovery = SimpleNamespace(available=False, stale_seconds=900)
    app.async_jobs = SimpleNamespace(tick=lambda: None)
    app.debug_traces = SimpleNamespace(cleanup=lambda: None)
    calls = []
    app.scheduler = SimpleNamespace(ensure_dispatcher=lambda: calls.append("dispatch"),
                                    pending_count=lambda: 0, inflight_count=lambda: 0)
    app.preprocessor = SimpleNamespace(enabled=False,
                                       ensure_running=lambda: calls.append("preprocessor"))
    app.agent_state = None
    app.telemetry = SimpleNamespace(enabled=False)
    app.logger = SimpleNamespace(debug=lambda *args: None,
                                 warning=lambda *args: pytest.fail("unexpected watchdog failure"))
    app._watchdog_loop()
    assert calls == ["dispatch", "preprocessor"]
