import threading

import pytest

from local_ai_hub.tiered_ollama import TieredOllamaRuntime


@pytest.mark.parametrize("entry", ["request", "request_stream", "request_interruptible"])
def test_changed_identity_does_not_unload_peer(entry):
    class Provider:
        def model_digest(self, model, *, force_refresh=False):
            assert force_refresh
            return "b" * 64

    runtime = object.__new__(TieredOllamaRuntime)
    runtime._lock = threading.RLock()
    runtime._runtime_for_model = lambda *_: ("fast", Provider(), object())
    runtime._handoff = lambda *_args, **_kwargs: pytest.fail("stale identity caused handoff")
    payload = {"model": "alias", "expected_model_digest": "a" * 64}
    if entry == "request_stream":
        result = runtime.request_stream("/api/chat", payload, lambda _: None)
    elif entry == "request_interruptible":
        result = runtime.request_interruptible("/api/chat", payload, lambda: False)
    else:
        result = runtime.request("/api/chat", payload)
    assert result["error_code"] == "model_identity_changed"
    assert result["request_not_sent"] and result["operation_not_started"]
