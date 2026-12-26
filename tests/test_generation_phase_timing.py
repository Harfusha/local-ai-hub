import pytest

from test_generation_execution_policy import MODEL, PROMPT, ROUTE, SYSTEM, InlineScheduler, _service
from local_ai_hub.telemetry_events import TelemetryEventMixin


@pytest.mark.parametrize("queue,service,expected", [
    (None, None, (None, None)),
    (0, 12.5, (0.0, 12.5)),
    (False, float("nan"), (None, None)),
    (-1, float("inf"), (None, None)),
])
def test_generation_preserves_measured_scheduler_phases(tmp_path, queue, service, expected):
    scheduler = InlineScheduler()
    scheduler.submit = lambda model, **kw: {
        **kw["execute"](), "_lah_scheduler_queue_wait_ms": queue,
        "_lah_scheduler_service_ms": service,
    }
    hub, _, _ = _service(tmp_path, scheduler=scheduler)
    result = hub._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker",
                           priority=5, route=ROUTE, use_cache=False)
    assert tuple(result["latency"].values()) == expected
    event = TelemetryEventMixin._clean_event(result["latency"])
    assert (event["queue_wait_measured"], event["service_measured"]) == tuple(
        int(value is not None) for value in expected
    )


def test_cached_generation_has_no_new_scheduler_phase(tmp_path):
    scheduler = InlineScheduler()
    scheduler.submit = lambda model, **kw: {
        **kw["execute"](), "_lah_scheduler_queue_wait_ms": 4,
        "_lah_scheduler_service_ms": 8,
    }
    hub, _, _ = _service(tmp_path, scheduler=scheduler)
    def generate():
        return hub._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker",
                             priority=5, route=ROUTE, use_cache=True)
    generate()
    cached = generate()
    assert cached["cache_layer"] == "exact"
    assert cached["latency"] == {"queue_wait_ms": None, "service_ms": None}
