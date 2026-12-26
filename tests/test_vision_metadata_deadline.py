import time
from types import SimpleNamespace
from unittest.mock import Mock

from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
from local_ai_hub.vision_service import VisionService


def test_cpu_vision_metadata_respects_parent_deadline_and_unknown_is_retryable():
    service = object.__new__(VisionService)
    service.scheduler = object()
    service.runtime = SimpleNamespace(request=Mock(return_value={"error": "timeout"}))
    payload = {"options": {"num_gpu": 0}}
    with deadline_scope(MonotonicDeadline(0.1)):
        result = service._runtime_cpu_resource("model", payload, {})
    assert 0 < service.runtime.request.call_args.kwargs["timeout"] <= 0.1
    assert result["error_code"] == "cpu_resource_metadata_unavailable"
    assert result["retryable"] and not result["terminal"]


def test_cpu_vision_expired_or_cancelled_never_queries_metadata():
    service = object.__new__(VisionService)
    service.scheduler = object()
    service.runtime = SimpleNamespace(request=Mock())
    payload = {"options": {"num_gpu": 0}}
    result = service._runtime_cpu_resource("model", payload, {}, deadline=time.monotonic() - 1)
    assert result["timed_out"] and result["request_not_sent"]
    result = service._runtime_cpu_resource("model", payload, {}, should_stop=lambda: True)
    assert result["cancelled"] and result["operation_not_started"]
    service.runtime.request.assert_not_called()
