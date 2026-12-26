from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
from local_ai_hub.service_helpers import _generation_cache_dispatch


def test_shared_generation_wait_respects_parent_deadline():
    class Cache:
        wait_timeout_seconds = 45

        def get_or_compute(self, key, compute, *, wait_timeout_seconds):
            assert 0 < wait_timeout_seconds <= 2
            return {"success": True}, False, True

    with deadline_scope(MonotonicDeadline(2)):
        result, hit, coalesced = _generation_cache_dispatch(
            Cache(), "key", lambda: None, lambda: None,
            use_cache=True, request_cancel_event=None,
        )
    assert result["success"] and not hit and coalesced


def test_expired_generation_does_not_dispatch_even_without_cache():
    def unexpected():
        raise AssertionError("expired request dispatched")

    with deadline_scope(MonotonicDeadline(0)):
        result, hit, coalesced = _generation_cache_dispatch(
            None, "key", unexpected, unexpected,
            use_cache=False, request_cancel_event=None,
        )
    assert result["error_code"] == "request_deadline_exceeded"
    assert result["operation_not_started"] and not hit and not coalesced
