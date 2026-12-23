from __future__ import annotations

from io import BytesIO
from urllib.error import HTTPError

import pytest

from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope


@pytest.mark.parametrize("calls,retries,expected_requests", [(1, 1, 1), (2, 0, 1), (2, 1, 2)])
def test_actual_transport_retries_cannot_refill_request_allowance(monkeypatch, calls, retries, expected_requests):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True, "request_attempts": 4, "retry_delay_seconds": 0}}
    runtime.base_url, runtime.timeout, runtime.llama_cpp = "http://127.0.0.1:11434", 2, None
    runtime.model_policy = ModelExecutionPolicy(runtime.config)
    attempted = []

    def allocate(request, **_kwargs):
        attempted.append(request.full_url)
        if len(attempted) == 1:
            raise HTTPError(request.full_url, 500, "Allocation failed", None, BytesIO(b"CUDA out of memory"))
        return BytesIO(b'{"response":"ok","done":true}\n')

    monkeypatch.setattr("local_ai_hub.ollama.urlopen", allocate)
    budget = ExecutionBudget.from_request(runtime.config, {"execution_budget": {
        "max_model_calls": calls, "max_retries": retries, "max_output_tokens": 1000}})
    with execution_budget_scope(budget):
        budget.reserve("small", 100, 128)
        result = runtime._request_stream_impl("/api/generate", {
            "model": "small", "prompt": "test", "stream": True,
            "options": {"num_predict": 128, "num_ctx": 8192}}, None)
    assert len(attempted) == expected_requests
    if expected_requests == 1:
        assert result["error_code"] == "execution_budget_exceeded"
    else:
        assert result["response"] == "ok"
    assert budget.snapshot()["usage"]["physical_calls"] == expected_requests
    assert budget.snapshot()["usage"]["model_calls"] == expected_requests


def test_generic_server_failure_does_not_repeat_physical_inference(monkeypatch):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True, "request_attempts": 4, "retry_delay_seconds": 0}}
    runtime.base_url, runtime.timeout, runtime.llama_cpp = "http://127.0.0.1:11434", 2, None
    attempts = []

    def unavailable(request, **_kwargs):
        attempts.append(request.full_url)
        raise HTTPError(request.full_url, 503, "Unavailable", None, BytesIO(b"temporarily unavailable"))

    monkeypatch.setattr("local_ai_hub.ollama.urlopen", unavailable)
    result = runtime._request_stream_impl("/api/generate", {
        "model": "small", "prompt": "test", "stream": True, "options": {"num_predict": 128}}, None)
    assert result["error_code"] == "provider_http_error"
    assert result["retryable"] is False
    assert len(attempts) == 1



def test_installed_unowned_generation_is_rejected_before_network_io(monkeypatch):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"_execution_manifest": {}, "ollama": {"enabled": True, "request_attempts": 1}}
    runtime.base_url, runtime.timeout, runtime.llama_cpp = "http://127.0.0.1:11434", 2, None
    monkeypatch.setattr("local_ai_hub.ollama.urlopen", lambda *_args, **_kwargs: pytest.fail("unowned inference reached backend"))
    result = runtime._request_stream_impl("/api/generate", {
        "model": "small", "prompt": "evaluate me", "options": {"num_predict": 8}}, None)
    assert result["error_code"] == "execution_scope_missing" and result["operation_not_started"]


@pytest.mark.parametrize("payload,allowed", [
    ({"model": "small", "prompt": "", "options": {"num_predict": 0}}, True),
    ({"model": "small", "prompt": "", "options": {"num_predict": 8}}, False),
    ({"model": "small", "prompt": "", "images": ["image"], "options": {"num_predict": 0}}, False),
    ({"model": "small", "prompt": "", "system": "generate", "options": {"num_predict": 0}}, False),
    ({"model": "small", "prompt": "test", "options": {"num_predict": 0}}, False),
])
def test_only_empty_zero_output_loads_are_exempt_from_inference_owner(payload, allowed):
    from types import SimpleNamespace
    from local_ai_hub.execution_admission import admit_transport
    runtime = SimpleNamespace(config={"_execution_manifest": {}})
    result = admit_transport(runtime, "/api/generate", payload, provider="ollama")
    assert (result is None) is allowed
