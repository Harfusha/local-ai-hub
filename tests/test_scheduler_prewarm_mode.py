import pytest

from local_ai_hub.operational_mode import set_operational_mode
from test_scheduler_execution_timing import _scheduler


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
