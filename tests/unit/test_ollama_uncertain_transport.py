from urllib.error import URLError

import pytest

from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize("mode", ["json", "interruptible", "stream"])
@pytest.mark.parametrize("failure, expected", [("reset", 1), ("refused", 2), ("timeout", 1)])
def test_model_transport_retries_only_before_connection(monkeypatch, mode, failure, expected):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True, "request_attempts": 2, "retry_delay_seconds": 0}}
    runtime.base_url = "http://127.0.0.1:1"
    runtime.timeout = 3
    runtime.llama_cpp = None
    runtime.loaded_model_inventory = lambda **_kwargs: {"complete": True, "models": []}
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        if failure == "timeout":
            raise TimeoutError("deadline")
        error = ConnectionRefusedError("refused") if failure == "refused" else ConnectionResetError("reset")
        raise URLError(error)

    monkeypatch.setattr("local_ai_hub.auxiliary_execution.admit_auxiliary_attempt", lambda *a, **k: None)
    monkeypatch.setattr("local_ai_hub.ollama.urlopen", fail)
    monkeypatch.setattr("local_ai_hub.ollama._open_interruptible_response", fail)
    payload = {"model": "fixture", "prompt": "test", "options": {"num_predict": 8}}
    if mode == "stream":
        result = runtime.request_stream("/api/generate", payload, None)
    else:
        result = runtime.request("/api/embed", payload, should_stop=(lambda: False) if mode == "interruptible" else None)
    assert len(calls) == expected
    assert bool(result.get("outcome_unknown")) is (failure != "refused")
    if failure != "refused":
        assert result["retryable"] is False
    else:
        assert result["operation_not_started"] is True


@pytest.mark.parametrize("mode", ["json", "interruptible", "stream"])
def test_error_after_response_open_never_claims_not_started(monkeypatch, mode):
    from contextlib import nullcontext
    from io import BytesIO

    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True, "request_attempts": 2, "retry_delay_seconds": 0}}
    runtime.base_url, runtime.timeout, runtime.llama_cpp = "http://127.0.0.1:1", 3, None
    runtime.loaded_model_inventory = lambda **_kwargs: {"complete": True, "models": []}
    calls = []

    class Response(BytesIO):
        status = 200

        def __next__(self):
            raise ConnectionRefusedError("read failed after response")

    def open_response(*args, **kwargs):
        calls.append(1)
        return Response()

    def fail_read(*args, **kwargs):
        raise ConnectionRefusedError("read failed after response")

    monkeypatch.setattr("local_ai_hub.auxiliary_execution.admit_auxiliary_attempt", lambda *a, **k: None)
    monkeypatch.setattr("local_ai_hub.ollama.urlopen", open_response)
    monkeypatch.setattr("local_ai_hub.ollama._open_interruptible_response", open_response)
    monkeypatch.setattr("local_ai_hub.ollama._read_response_body", fail_read)
    monkeypatch.setattr("local_ai_hub.ollama._cancel_response_on_stop", lambda *a, **k: nullcontext())
    payload = {"model": "fixture", "prompt": "test", "options": {"num_predict": 8}}
    if mode == "stream":
        result = runtime.request_stream("/api/generate", payload, None)
    else:
        result = runtime.request("/api/embed", payload, should_stop=(lambda: False) if mode == "interruptible" else None)
    assert len(calls) == 1, result
    assert result["outcome_unknown"] is True
    assert not result.get("operation_not_started")
