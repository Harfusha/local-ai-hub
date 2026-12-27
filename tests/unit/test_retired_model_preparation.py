import pytest

from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected
from local_ai_hub.service_commands import ServiceCommandMixin
from local_ai_hub.model_retirement import retired_inference_response
from local_ai_hub.llama_cpp import LlamaCppRouter


@pytest.mark.parametrize("endpoint", ["/api/chat", "/api/generate", "/api/embed", "/api/embeddings"])
def test_retired_inference_rejected_at_provider_boundary(monkeypatch, endpoint):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    runtime = object.__new__(OllamaRuntime)
    result = runtime.request(endpoint, {
        "model": "library/qwen2.5-coder:3b-instruct-q4_K_M", "input": "test", "prompt": "test",
    })
    assert result["error_code"] == "model_retired_on_host"
    assert result["request_not_sent"] and result["operation_not_started"]
    assert result["terminal"] and result["retryable"] is False
    assert retired_inference_response(endpoint, {"model": "other-model", "input": "test"}) is None


@pytest.mark.parametrize("requested", ["qwen2.5-coder:3b", "primary"])
def test_hardware_benchmark_reports_retired_identity_before_dispatch(monkeypatch, requested):
    from local_ai_hub.benchmark import HardwareBenchmarkRunner

    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    runner = object.__new__(HardwareBenchmarkRunner)
    runner.config = {"models": {"primary": "qwen2.5-coder:3b"}}
    result = runner._run_attempt(model=requested)
    assert result["error_code"] == "model_retired_on_host"
    assert result["model"] == "qwen2.5-coder:3b"
    assert result["request_not_sent"] and result["operation_not_started"]
    assert result["terminal"] and result["retryable"] is False


@pytest.mark.parametrize("model", ["qwen2.5-coder:3b", "library/qwen2.5-coder:3b-instruct-q4_K_M"])
def test_retired_preparation_rejected_before_provider_access(monkeypatch, model):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    runtime = object.__new__(OllamaRuntime)
    with pytest.raises(ModelPreparationAdmissionRejected) as exc:
        runtime.prepare_model(model)
    assert exc.value.operation_not_started
    assert exc.value.admission["reason"] == "model_retired_on_host"
    assert exc.value.admission["retryable"] is False


@pytest.mark.parametrize("explicit", [True, False])
def test_proxy_rejects_retired_model_before_dispatch(monkeypatch, explicit):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    service = object.__new__(ServiceCommandMixin)
    service.config = {"models": {"primary": "qwen2.5-coder:3b"}}
    payload = {"messages": [{"role": "user", "content": "test"}]}
    if explicit:
        payload["model"] = "qwen2.5-coder:3b"
    result = service.proxy_request("/api/chat", payload, source="proxy:/api/chat")
    assert result["error_code"] == "model_retired_on_host"
    assert result["request_not_sent"] and result["operation_not_started"]


@pytest.mark.parametrize("endpoint", ["/api/chat", "/api/generate"])
def test_internal_dispatch_rejects_retired_model_before_backend(monkeypatch, endpoint):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    runtime = object.__new__(OllamaRuntime)
    result = runtime.request_stream(endpoint, {"model": "qwen2.5-coder:3b", "prompt": "test"}, None)
    assert result["error_code"] == "model_retired_on_host"
    assert result["request_not_sent"] and result["operation_not_started"]


def test_retired_unload_is_allowed_only_without_generation(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    payload = {"model": "qwen2.5-coder:3b", "prompt": "", "keep_alive": 0, "options": {"num_predict": 0}}
    assert retired_inference_response("/api/generate", payload) is None
    assert retired_inference_response("/api/generate", {**payload, "prompt": "generate"})


@pytest.mark.parametrize("endpoint", ["/api/chat", "/api/generate"])
def test_llama_cpp_rejects_retired_model_before_admission(monkeypatch, endpoint):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    router = object.__new__(LlamaCppRouter)
    monkeypatch.setattr(router, "_entry", lambda model: ({}, "http://127.0.0.1"))
    result = router.request_stream(endpoint, {"model": "qwen2.5-coder:3b", "prompt": "test"}, None)
    assert result["error_code"] == "model_retired_on_host"
    assert result["request_not_sent"] and result["operation_not_started"]


def test_llama_cpp_unloads_without_generation(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    router = object.__new__(LlamaCppRouter)
    monkeypatch.setattr(router, "_entry", lambda model: ({}, "http://127.0.0.1"))
    calls = []
    monkeypatch.setattr(router, "unload_model", lambda model, **kwargs: calls.append(model) or True)
    result = router.request_stream("/api/generate", {"model": "qwen2.5-coder:3b", "prompt": "", "keep_alive": 0}, None)
    assert result["done_reason"] == "unload" and calls == ["qwen2.5-coder:3b"]
