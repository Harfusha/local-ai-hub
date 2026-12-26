import time

from test_generation_execution_policy import MODEL, PROMPT, ROUTE, SYSTEM, InlineScheduler, _service


def test_short_explicit_deadline_expires_before_handoff(tmp_path):
    class DelayedScheduler(InlineScheduler):
        def submit(self, model, **kwargs):
            time.sleep(0.02)
            return super().submit(model, **kwargs)

    service, runtime, _ = _service(tmp_path, scheduler=DelayedScheduler())
    result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker",
                               priority=5, route=ROUTE, request_timeout_seconds=0.005, use_cache=False)
    assert result["success"] is False
    assert result["operation_not_started"] is True
    assert not runtime.calls
