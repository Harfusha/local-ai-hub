import pytest

from local_ai_hub.operational_mode import set_operational_mode
from test_scheduler_execution_timing import _scheduler


@pytest.fixture(autouse=True)
def idle_host(monkeypatch):
    monkeypatch.setattr("local_ai_hub.scheduler.opencode_has_priority", lambda: False)


def test_idle_prewarm_yields_to_opencode_before_inventory(tmp_path, monkeypatch):
    monkeypatch.setattr("local_ai_hub.scheduler.opencode_has_priority", lambda: True)
    scheduler, prepared = _scheduler(tmp_path)
    scheduler.runtime.installed_models = lambda: pytest.fail("unnecessary inventory")
    try:
        assert not scheduler.prewarm("model")
        assert prepared == []
    finally:
        scheduler.close()


@pytest.mark.parametrize("installed", [False, True])
def test_prewarm_respects_mode_and_stops_when_scheduler_stops(tmp_path, installed):
    scheduler, _prepared = _scheduler(tmp_path)
    if installed:
        scheduler.config["_execution_manifest"] = {}
    try:
        set_operational_mode(tmp_path, "gaming")
        assert not scheduler.prewarm("model")
        set_operational_mode(tmp_path, "active")
        calls = []

        def switch(model, *, should_stop, deadline):
            calls.append(model)
            assert deadline > 0 and not should_stop()
            scheduler._running = False
            assert should_stop()
            scheduler._running = True
            set_operational_mode(tmp_path, "gaming")
            assert should_stop()
            set_operational_mode(tmp_path, "active")
            return True

        scheduler._perform_switch = switch
        assert scheduler.prewarm("model")
        assert calls == ["model"]
    finally:
        scheduler.close()


def test_prewarm_delegates_cold_start_to_bounded_preparation(tmp_path):
    scheduler, _ = _scheduler(tmp_path)
    calls = []
    scheduler.runtime.is_online = lambda: False
    def unavailable_inventory():
        raise AssertionError("cold inventory is unavailable")
    scheduler.runtime.installed_models = unavailable_inventory

    def unbounded_start():
        raise AssertionError("startup must run inside model preparation")

    def switch(model, *, should_stop, deadline):
        calls.append(model)
        assert deadline > 0 and not should_stop()
        return True

    scheduler.runtime.ensure_running = unbounded_start
    scheduler._perform_switch = switch
    try:
        assert scheduler.prewarm("model")
        assert calls == ["model"]
    finally:
        scheduler.close()
