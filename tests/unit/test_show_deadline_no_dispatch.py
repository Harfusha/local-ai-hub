import time

from local_ai_hub.http_ollama_compat import show_response, tags_response
from local_ai_hub.monotonic_deadline import MonotonicDeadline, current_deadline, deadline_scope


def test_expired_parent_deadline_never_dispatches_metadata():
    class Runtime:
        def model_digest(self, *args, **kwargs):
            raise AssertionError("expired deadline must not read identity")

        def request(self, *args, **kwargs):
            raise AssertionError("expired deadline must not dispatch")

    with deadline_scope(MonotonicDeadline.from_deadline(time.monotonic() - 1)):
        status, result = show_response(Runtime(), "example")

    assert status == 503
    assert result["error_code"] == "model_metadata_deadline_exceeded"
    assert result["operation_not_started"] is True


def test_tags_respects_parent_deadline_and_passes_budget_to_inventory():
    calls = []

    class Runtime:
        def model_listing_inventory(self):
            calls.append(current_deadline())
            return {"complete": True, "models": []}

    parent = MonotonicDeadline.from_timeout(1)
    with deadline_scope(parent):
        assert tags_response(Runtime())["complete"] is True
    assert calls == [parent]

    with deadline_scope(MonotonicDeadline.from_deadline(time.monotonic() - 1)):
        assert tags_response(Runtime())["complete"] is False
    assert calls == [parent]


def test_native_show_uses_single_attempt_for_each_bounded_phase():
    from local_ai_hub.ollama import OllamaRuntime

    runtime = object.__new__(OllamaRuntime)
    calls = []
    runtime.model_digest = lambda model, **options: calls.append(("digest", options)) or "a" * 64
    runtime.request = lambda endpoint, payload, **options: (
        calls.append((endpoint, options)) or {"details": {"format": "gguf"}}
    )
    status, result = show_response(runtime, "example")
    assert status == 200 and result["identity_available"]
    assert [name for name, _ in calls] == ["digest", "/api/show", "digest"]
    assert all(options["single_attempt"] is True for _, options in calls)


def test_native_request_forwards_single_attempt_to_stream():
    from local_ai_hub.ollama import OllamaRuntime

    runtime = object.__new__(OllamaRuntime)
    calls = []
    runtime._request_stream_tracked = lambda *args, **kwargs: calls.append(kwargs) or {"done": True}
    assert runtime.request("/api/chat", {"model": "example"}, single_attempt=True)["done"]
    assert calls[0]["single_attempt"] is True
