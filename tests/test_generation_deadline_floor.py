import time
from unittest.mock import Mock

from test_generation_execution_policy import MODEL, PROMPT, ROUTE, SYSTEM, _service

from local_ai_hub import monotonic_deadline, service_generation
from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope


def test_short_parent_deadline_is_preserved_at_scheduler_and_backend(tmp_path, monkeypatch):
    service, runtime, scheduler = _service(tmp_path)
    clock = Mock(wraps=time)
    clock.monotonic.return_value = time.monotonic()
    monkeypatch.setattr(service_generation, "time", clock)
    monkeypatch.setattr(monotonic_deadline, "time", clock)
    observed = {}
    original_submit = scheduler.submit
    original_request = runtime.request_interruptible

    def submit(model, **kwargs):
        observed["queue"] = kwargs["wait_timeout"]
        return original_submit(model, **kwargs)

    def request(endpoint, payload, **kwargs):
        observed["backend"] = kwargs["timeout"]
        return original_request(endpoint, payload, **kwargs)

    scheduler.submit = submit
    runtime.request_interruptible = request
    with deadline_scope(MonotonicDeadline(0.045)):
        service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker",
                          priority=5, route=ROUTE, use_cache=False)
    assert 0 < observed["queue"] < 0.046
    assert 0 < observed["backend"] < 0.046
