from types import SimpleNamespace

import local_ai_hub.app  # Initialize the app/runtime mixin cycle.
from local_ai_hub.app_runtime import AppRuntimeMixin, _record_optional_telemetry


def test_prewarm_diagnostics_failure_does_not_change_success():
    class BrokenTelemetry:
        def record_system(self, *args, **kwargs):
            raise OSError("diagnostics unavailable")

        def record_error(self, *args, **kwargs):
            raise OSError("diagnostics unavailable")

    attempts = []

    def prewarm():
        attempts.append(True)
        _record_optional_telemetry(BrokenTelemetry(), "record_system", "prewarm_ready", model="test")
        return True

    assert prewarm() is True
    assert attempts == [True]
    _record_optional_telemetry(BrokenTelemetry(), "record_error", "prewarm", "startup_model", RuntimeError())


def test_watchdog_survives_diagnostic_writer_failure(monkeypatch):
    import itertools
    from local_ai_hub import app_runtime

    iterations = []
    ticks = itertools.count(100, 60)
    monkeypatch.setattr(app_runtime, "time", SimpleNamespace(monotonic=lambda: next(ticks)))

    class Shutdown:
        def __init__(self):
            self.ticks = 0

        def wait(self, interval):
            self.ticks += 1
            return self.ticks > 2

    def failed_health_check():
        iterations.append(True)
        raise RuntimeError("health check failed")

    def failed_diagnostics(*args, **kwargs):
        raise OSError("diagnostics unavailable")

    runtime = object.__new__(AppRuntimeMixin)
    runtime.config = {}
    runtime._shutdown = Shutdown()
    runtime.recovery = SimpleNamespace(available=True, stale_seconds=1, mark_abandoned=failed_health_check)
    runtime.telemetry = SimpleNamespace(record_error=failed_diagnostics)
    runtime.logger = SimpleNamespace(warning=lambda *args: None)
    runtime._watchdog_loop()
    assert len(iterations) == 2
