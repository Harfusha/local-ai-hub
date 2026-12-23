from types import SimpleNamespace

import pytest

from local_ai_hub.service_eval import eval_suite


def _services(responses):
    calls = []

    def request(endpoint, payload):
        calls.append((endpoint, payload["model"]))
        return responses.pop(0)

    return SimpleNamespace(
        config={"models": {"fast_code": "test-model"}},
        runtime=SimpleNamespace(request=request),
        scheduler=None,
        calls=calls,
    )


def _suite(services):
    return eval_suite(services, {
        "model": "test-model",
        "cases": [
            {"id": "a", "input": "first", "expected": "answer"},
            {"id": "b", "input": "second", "expected": "answer"},
        ],
    })


@pytest.mark.parametrize("flag", [
    {"success": False}, {"partial": True}, {"output_truncated": True},
    {"stop_reason": "length"}, {"done": False},
])
def test_incomplete_eval_output_cannot_pass_even_when_it_contains_answer(flag):
    services = _services([{"response": "answer", **flag}, {"response": "answer"}])
    result = _suite(services)
    assert result["success"] is False
    assert result["summary"]["benchmark_valid"] is False
    assert result["summary"]["execution_failures"] == 1
    assert result["cases"][0]["passed"] is False
    assert result["cases"][1]["passed"] is True


def test_unknown_eval_outcome_does_not_dispatch_next_case():
    services = _services([{"response": "answer", "outcome_unknown": True}])
    result = _suite(services)
    assert len(services.calls) == 1
    assert result["outcome_unknown"] is True
    assert result["retryable"] is False
    assert result["summary"]["not_run"] == 1
    assert result["summary"]["benchmark_valid"] is False


def test_complete_eval_results_remain_valid():
    result = _suite(_services([{"response": "answer"}, {"response": "wrong"}]))
    assert result["success"] is True
    assert result["summary"]["benchmark_valid"] is True
    assert result["summary"]["passed"] == 1


def test_text_suite_does_not_claim_to_evaluate_images():
    services = _services([])
    result = eval_suite(services, {"model": "test-model", "benchmark_kind": "vision"})
    assert result["error_code"] == "unsupported_benchmark_kind"
    assert result["success"] is False
    assert services.calls == []


def test_eval_cancelled_before_dispatch_does_not_run_cases():
    import threading
    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT

    services = _services([])
    event = threading.Event()
    event.set()
    token = CURRENT_REQUEST_CANCEL_EVENT.set(event)
    try:
        result = _suite(services)
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    assert services.calls == []
    assert result["cancelled"] is True
    assert result["summary"]["not_run"] == 2
    assert result["summary"]["benchmark_valid"] is False


def test_eval_passes_cancellation_to_scheduler_and_stops_after_cancel():
    import threading
    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT
    from local_ai_hub.scheduler import SchedulerCancelledError

    event = threading.Event()
    services = _services([])
    calls = []

    def submit(model, **kwargs):
        calls.append(model)
        assert not kwargs["cancel_event"].is_set()
        event.set()
        assert kwargs["cancel_event"].is_set()
        raise SchedulerCancelledError(SimpleNamespace(id="job-test"), "pending")

    services.scheduler = SimpleNamespace(submit=submit)
    token = CURRENT_REQUEST_CANCEL_EVENT.set(event)
    try:
        result = _suite(services)
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    assert calls == ["test-model"]
    assert result["cancelled"] is True
    assert result["cases"][0]["operation_not_started"] is True
    assert result["summary"]["not_run"] == 1


def test_linked_operation_cancel_does_not_cancel_its_parent():
    import threading
    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT
    from local_ai_hub.service_cancellation import resolve_request_cancel_event

    parent = threading.Event()
    explicit = threading.Event()
    token = CURRENT_REQUEST_CANCEL_EVENT.set(parent)
    try:
        linked = resolve_request_cancel_event(explicit)
        assert not linked.is_set()
        linked.set()
        assert linked.is_set()
        assert not parent.is_set()
        assert not explicit.is_set()
        other = resolve_request_cancel_event(explicit)
        parent.set()
        assert other.is_set()
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
