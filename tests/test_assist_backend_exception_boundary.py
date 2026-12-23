from __future__ import annotations

import threading

import pytest

from local_ai_hub.service_bounded_assist import ServiceBoundedAssistMixin


REQUEST = {
    "task_kind": "extract",
    "purpose": "bounded_assist_smoke",
    "language": "en",
    "text": "The due date is 2026-12-20.",
    "fields": {"due_date": "string"},
}


class RaisingService(ServiceBoundedAssistMixin):
    def __init__(self, error: Exception) -> None:
        self.config = {"models": {"fast_code": "qwen2.5-coder:3b"}}
        self.error = error

    def _generate(self, *_args, **_kwargs):
        raise self.error


@pytest.mark.parametrize(
    ("error", "code", "status"),
    [
        (RuntimeError("private backend detail"), "assist_backend_failure", 503),
        (TimeoutError("private timeout detail"), "assist_backend_timeout", 504),
    ],
)
def test_backend_exception_is_a_bounded_failure(error, code, status):
    result = RaisingService(error).assist(REQUEST)

    assert result["success"] is False
    assert result["complete"] is False
    assert result["error_code"] == code
    assert result["status_code"] == status
    assert result["error_type"] == type(error).__name__
    assert result["operation_not_started"] is False
    assert "private" not in repr(result)


def test_backend_exception_after_cancellation_keeps_cancelled_result():
    cancel_event = threading.Event()
    service = RaisingService(RuntimeError("private cancellation detail"))

    def cancelled_generation(*_args, **_kwargs):
        cancel_event.set()
        raise service.error

    service._generate = cancelled_generation
    result = service.assist(REQUEST, cancel_event=cancel_event)

    assert result["error_code"] == "cancelled"
    assert result["status_code"] == 409
    assert result["operation_not_started"] is False
    assert "private" not in repr(result)


def test_unknown_backend_outcome_is_not_marked_terminal_or_retryable():
    class UnknownOutcome(RuntimeError):
        outcome_unknown = True
        scheduler_job_id = 17
        state = "running"

    result = RaisingService(UnknownOutcome("private backend detail")).assist(REQUEST)

    assert result["error_code"] == "assist_backend_outcome_unknown"
    assert result["outcome_unknown"] is True
    assert result["terminal"] is False
    assert result["retryable"] is False
    assert result["scheduler_job_id"] == 17
    assert result["scheduler_state"] == "running"
    assert "private" not in repr(result)
