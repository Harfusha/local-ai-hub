from contextlib import contextmanager, nullcontext
from threading import Event
from types import SimpleNamespace

import pytest

from local_ai_hub import ollama


@pytest.mark.parametrize("endpoint", ["/api/embed", "/api/tags"])
@pytest.mark.parametrize("stop", ["cancel", "deadline"])
def test_response_boundary_preserves_dispatched_outcome(monkeypatch, endpoint, stop):
    runtime = ollama.OllamaRuntime.__new__(ollama.OllamaRuntime)
    runtime.config = {"ollama": {"request_attempts": 2}}
    runtime.base_url = "http://127.0.0.1"
    clock = [0.0]
    cancelled = Event()
    calls = []

    @contextmanager
    def open_response(_request, _deadline, _stop, *, on_dispatch):
        calls.append(1)
        on_dispatch()
        yield SimpleNamespace(status=200)

    def read_response(*_args):
        if stop == "cancel":
            cancelled.set()
        else:
            clock[0] = 2.0
        return b'{"ok":true}'

    monkeypatch.setattr(ollama, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    from local_ai_hub import auxiliary_execution
    monkeypatch.setattr(auxiliary_execution, "admit_auxiliary_attempt", lambda *_a, **_kw: None)
    monkeypatch.setattr(ollama, "_admit_nested_model_retry", lambda *_a: True)
    monkeypatch.setattr(ollama, "_open_interruptible_response", open_response)
    monkeypatch.setattr(ollama, "_cancel_response_on_stop", lambda *_a: nullcontext())
    monkeypatch.setattr(ollama, "_read_response_body", read_response)
    result = runtime._request_json_interruptible(
        endpoint, {}, timeout=1.0, should_stop=cancelled.is_set, deadline=None,
    )
    assert calls == [1]
    assert result.get("outcome_unknown", False) is (endpoint == "/api/embed")
    if stop == "cancel":
        assert result["preempted"] is True
    else:
        assert result["timed_out"] is True
    if endpoint == "/api/embed":
        assert result["retryable"] is False


@pytest.mark.parametrize("body", [b'not-json', b'[]'])
def test_invalid_provider_response_is_not_retryable(monkeypatch, body):
    from local_ai_hub import auxiliary_execution

    runtime = ollama.OllamaRuntime.__new__(ollama.OllamaRuntime)
    runtime.config = {"ollama": {"request_attempts": 2}}
    runtime.base_url = "http://127.0.0.1"
    calls = []

    @contextmanager
    def open_response(_request, _deadline, _stop, *, on_dispatch):
        calls.append(1)
        on_dispatch()
        yield SimpleNamespace(status=200)

    monkeypatch.setattr(auxiliary_execution, "admit_auxiliary_attempt", lambda *_a, **_kw: None)
    monkeypatch.setattr(ollama, "_admit_nested_model_retry", lambda *_a: True)
    monkeypatch.setattr(ollama, "_open_interruptible_response", open_response)
    monkeypatch.setattr(ollama, "_cancel_response_on_stop", lambda *_a: nullcontext())
    monkeypatch.setattr(ollama, "_read_response_body", lambda *_a: body)
    result = runtime._request_json_interruptible(
        "/api/embed", {}, timeout=1.0, should_stop=None, deadline=None,
    )
    assert calls == [1]
    assert result["error_code"] == "invalid_provider_response"
    assert result["terminal"] is True and result["retryable"] is False


@pytest.mark.parametrize("endpoint", ["/api/embed", "/api/tags"])
def test_error_body_timeout_keeps_inference_uncertain(monkeypatch, endpoint):
    from urllib.error import HTTPError
    from local_ai_hub import auxiliary_execution

    runtime = ollama.OllamaRuntime.__new__(ollama.OllamaRuntime)
    runtime.config = {"ollama": {"request_attempts": 2}}
    runtime.base_url = "http://127.0.0.1"
    calls = []

    @contextmanager
    def open_response(_request, _deadline, _stop, *, on_dispatch):
        calls.append(1)
        on_dispatch()
        raise HTTPError("http://127.0.0.1", 503, "busy", {}, None)
        yield

    def timeout(*_args):
        raise TimeoutError("body timeout")

    monkeypatch.setattr(auxiliary_execution, "admit_auxiliary_attempt", lambda *_a, **_kw: None)
    monkeypatch.setattr(ollama, "_admit_nested_model_retry", lambda *_a: True)
    monkeypatch.setattr(ollama, "_open_interruptible_response", open_response)
    monkeypatch.setattr(ollama, "_read_http_error_body", timeout)
    result = runtime._request_json_interruptible(
        endpoint, {}, timeout=1.0, should_stop=None, deadline=None,
    )
    assert calls == [1]
    assert result["timed_out"] is True
    assert result.get("outcome_unknown", False) is (endpoint == "/api/embed")
