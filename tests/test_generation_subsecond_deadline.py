from local_ai_hub.monotonic_deadline import MonotonicDeadline, current_deadline, deadline_scope

from test_generation_execution_policy import MODEL, PROMPT, ROUTE, SYSTEM, InlineScheduler, _service


def test_short_explicit_deadline_expires_before_handoff(tmp_path):
    class DelayedScheduler(InlineScheduler):
        def submit(self, model, **kwargs):
            # Expire only after reaching the handoff, regardless of host load.
            deadline = current_deadline()
            assert deadline is not None
            deadline.shorten_to(MonotonicDeadline(0))
            return super().submit(model, **kwargs)

    service, runtime, _ = _service(tmp_path, scheduler=DelayedScheduler())
    result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker",
                               priority=5, route=ROUTE, request_timeout_seconds=5, use_cache=False)
    assert result["success"] is False
    assert result["operation_not_started"] is True
    assert not runtime.calls


def test_late_predispatch_rejection_preserves_no_send_evidence(tmp_path):
    class RejectingScheduler(InlineScheduler):
        def submit(self, model, **kwargs):
            # Model a late rejection after the scheduler accepted the handoff.
            deadline.shorten_to(MonotonicDeadline(0))
            return {"success": False, "error_code": "vram_admission_rejected",
                    "request_not_sent": True, "operation_not_started": True,
                    "terminal": True, "retryable": False}

    service, runtime, _ = _service(tmp_path, scheduler=RejectingScheduler())
    with deadline_scope(MonotonicDeadline(60)) as deadline:
        result = service._generate(MODEL, PROMPT, SYSTEM, 64, 0.0, source="delegate:worker",
                                   priority=5, route=ROUTE, request_timeout_seconds=1, use_cache=False)
    assert result["success"] is False
    assert result["error_code"] == "vram_admission_rejected", result
    assert result.get("request_not_sent") is True, result
    assert not runtime.calls
