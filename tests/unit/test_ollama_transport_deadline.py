import time

import pytest

from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
from local_ai_hub.ollama import OllamaRuntime


def test_expired_parent_prevents_even_metadata_routing():
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    with deadline_scope(MonotonicDeadline.from_deadline(time.monotonic() - 1)):
        result = runtime.request("/api/show", {"model": "example"})
    assert result["request_not_sent"] is True
    assert result["operation_not_started"] is True


@pytest.mark.parametrize("timeout", [0, -1])
def test_expired_transport_budget_never_dispatches(timeout):
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    assert runtime.request("/api/show", {"model": "example"}, timeout=timeout)["timed_out"] is True
    assert runtime._request_json_interruptible("/api/show", {}, timeout=timeout,
                                               should_stop=None, deadline=None)["timed_out"] is True


def test_stream_checks_deadline_before_identity_probe():
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime._recheck_expected_model_digest = lambda *_: pytest.fail("expired identity probe")
    result = runtime._request_stream_tracked("/api/generate", {"model": "example"}, None, timeout=0)
    assert result["request_not_sent"] is True


def test_stream_does_not_dispatch_after_slow_identity_probe():
    runtime = OllamaRuntime.__new__(OllamaRuntime)

    def probe(_endpoint, payload):
        time.sleep(0.02)
        return payload, None

    runtime._recheck_expected_model_digest = probe
    result = runtime._request_stream_tracked("/api/generate", {"model": "example"}, None, timeout=0.005)
    assert result["request_not_sent"] is True
    assert result["timed_out"] is True
