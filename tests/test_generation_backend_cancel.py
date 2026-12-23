"""Backend cancellation must not start another model or serve stale output."""

from local_ai_hub.cache import MemoryLRUCache, SingleFlightCache
from test_generation_execution_policy import _generate, _service


def test_backend_cancellation_stops_fallback_and_stale_reuse(tmp_path, monkeypatch):
    service, runtime, _scheduler = _service(tmp_path)
    assert _generate(service)["success"] is True
    service.generation_cache = SingleFlightCache(MemoryLRUCache())
    runtime.calls.clear()
    runtime.behavior = lambda **_: {"cancelled": True, "error": "backend cancelled"}
    monkeypatch.setattr(service, "_fallback_models", lambda _: ["other:1.5b"])

    result = _generate(service)

    assert result["success"] is False
    assert result.get("preempted") is True
    assert not result.get("stale_fallback")
    assert len(runtime.calls) == 1


def test_generation_honors_request_cancel_with_explicit_caller_event(tmp_path):
    import threading
    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT

    service, runtime, _scheduler = _service(tmp_path)
    request_cancel = threading.Event()
    request_cancel.set()
    caller_cancel = threading.Event()
    token = CURRENT_REQUEST_CANCEL_EVENT.set(request_cancel)
    try:
        result = _generate(service, cancel_event=caller_cancel)
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    assert result["success"] is False
    assert runtime.calls == []
    assert not caller_cancel.is_set()
