from __future__ import annotations

from contextlib import nullcontext
from copy import deepcopy
from io import BytesIO
import json
from types import SimpleNamespace

import pytest

from local_ai_hub import backend_execution_identity, llama_cpp
from local_ai_hub.execution_admission import qualification_boundary
from local_ai_hub.llm_context_recovery import recovery_route
from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope


def router(monkeypatch, *, installed=True):
    config = {"ollama": {"enabled": False}, "llama_cpp": {"mode": "on", "backend": "cpu", "models": {
        "small": {"url": "http://127.0.0.1:12438", "served_model": "small-alias", "context_length": 8192}}}}
    if installed:
        config["_execution_manifest"] = {}
    fallback = recovery_route("small", config["llama_cpp"]["models"]["small"])
    result = llama_cpp.LlamaCppRouter(config, managed_runtime=SimpleNamespace(recovery_entry=lambda _: deepcopy(fallback)))
    monkeypatch.setattr(backend_execution_identity, "observe_llama_cpp_identity",
                        lambda *_args, **_kwargs: {"provider": "llama.cpp-cpu", "device_kind": "cpu"})
    return result


def payload():
    return {"model": "small", "prompt": "Retain this entire input", "options": {"num_predict": 32, "num_ctx": 8192}}


def test_direct_native_unowned_call_stops_before_model_load_or_request(monkeypatch):
    native = router(monkeypatch)
    monkeypatch.setattr(native, "ensure_model", lambda *_args, **_kwargs: pytest.fail("unowned model load"))
    result = native.request_stream("/api/generate", payload(), None)
    assert result["error_code"] == "execution_scope_missing" and result["operation_not_started"]


def test_exact_native_evaluation_scope_sends_one_request_without_double_charge(monkeypatch):
    native = router(monkeypatch)
    request = payload()
    attempted = []
    monkeypatch.setattr(native, "ensure_model", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(llama_cpp, "_cancel_response_on_stop", lambda *_args: nullcontext())

    def transport(req, *_args):
        attempted.append(json.loads(req.data))
        return BytesIO(b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}],"usage":{"prompt_tokens":10,"completion_tokens":1}}\n\ndata: [DONE]\n\n')

    monkeypatch.setattr(llama_cpp, "_open_interruptible_response", transport)
    budget = ExecutionBudget.from_request(native.config, {})
    with execution_budget_scope(budget):
        budget.reserve("small", 100, 32)
        with qualification_boundary(native.config, endpoint="/api/generate", payload=request, provider="llama.cpp-cpu"):
            result = native.request_stream("/api/generate", request, None)
    assert result["done"] and result["response"] == "ok"
    assert len(attempted) == 1 and budget.snapshot()["usage"]["physical_calls"] == 1


@pytest.mark.parametrize("calls,retries,attempts", [(1, 1, 1), (2, 0, 1), (2, 1, 2)])
def test_portable_native_recovery_accounts_for_every_physical_attempt(monkeypatch, calls, retries, attempts):
    native = router(monkeypatch, installed=False)
    attempted = []

    def execute(*_args):
        attempted.append(True)
        return {"error": "out of memory"} if len(attempted) == 1 else {
            "done": True, "response": "ok", "prompt_eval_count": 20, "eval_count": 1}

    monkeypatch.setattr(native, "_request_stream_once", execute)
    monkeypatch.setattr(native, "_quiesce_for_recovery", lambda *_args: True)
    budget = ExecutionBudget.from_request(native.config, {"execution_budget": {
        "max_model_calls": calls, "max_retries": retries, "max_output_tokens": 1000}})
    with execution_budget_scope(budget):
        budget.reserve("small", 100, 32)
        result = native.request_stream("/api/generate", payload(), None)
    assert len(attempted) == attempts
    assert budget.snapshot()["usage"]["physical_calls"] == attempts
    if attempts == 1:
        assert result["error_code"] == "execution_budget_exceeded" and not native._active_recoveries
    else:
        assert result["done"] and result["_lah_retry_count"] == 1


def test_installed_native_cannot_silently_change_allocated_preset(monkeypatch):
    native = router(monkeypatch)
    monkeypatch.setattr(native, "_request_stream_once", lambda *_args: {"error": "out of memory"})
    monkeypatch.setattr(native, "_quiesce_for_recovery", lambda *_args: pytest.fail("unadmitted resource change"))
    result = native.request_stream("/api/generate", payload(), None)
    assert result["context_recovery"]["reason"] == "qualified_resource_readmission_required"
    assert result["retryable"] is False and not native._active_recoveries


def test_native_scope_rechecks_provider_after_model_readiness(monkeypatch):
    native = router(monkeypatch)
    request = payload()
    monkeypatch.setattr(native, "ensure_model", lambda *_args, **_kwargs: (
        monkeypatch.setattr(backend_execution_identity, "observe_llama_cpp_identity", lambda *_args, **_kwargs: None) or True))
    monkeypatch.setattr(llama_cpp, "_open_interruptible_response", lambda *_args: pytest.fail("changed native provider"))
    budget = ExecutionBudget.from_request(native.config, {})
    with execution_budget_scope(budget):
        budget.reserve("small", 100, 32)
        with qualification_boundary(native.config, endpoint="/api/generate", payload=request, provider="llama.cpp-cpu"):
            result = native.request_stream("/api/generate", request, None)
    assert result["error_code"] == "execution_contract_mismatch"


def test_native_chat_adapter_does_not_silently_template_raw_fim(monkeypatch):
    native = router(monkeypatch)
    request = {**payload(), "raw": True}
    monkeypatch.setattr(native, "ensure_model", lambda *_args, **_kwargs: pytest.fail("raw contract reached chat model"))
    budget = ExecutionBudget.from_request(native.config, {})
    with execution_budget_scope(budget):
        budget.reserve("small", 100, 32)
        with qualification_boundary(native.config, endpoint="/api/generate", payload=request, provider="llama.cpp-cpu"):
            result = native.request_stream("/api/generate", request, None)
    assert result["error_code"] == "execution_contract_mismatch" and "raw" in result["error"]


@pytest.mark.parametrize("endpoint", ["/api/generate", "/api/chat"])
def test_native_translation_preserves_inline_images_and_explicit_controls(endpoint):
    # A synthetic byte string only verifies lossless transport, not image/model quality.
    message = {"role": "user", "content": "Inspect exactly this", "images": ["aW1hZ2U="]}
    request = ({"model": "small", "prompt": message["content"], "images": message["images"]}
               if endpoint.endswith("generate") else {"model": "small", "messages": [message]})
    request.update({"tools": [], "tool_choice": "none", "response_format": {"type": "json_object"}})
    before = deepcopy(request)
    translated = llama_cpp.LlamaCppRouter._openai_payload(endpoint, request, {})
    assert translated["messages"][-1]["content"] == [
        {"type": "text", "text": message["content"]},
        {"type": "image_url", "image_url": {"url": "data:image/unknown;base64,aW1hZ2U="}}]
    assert translated["tool_choice"] == "none" and translated["response_format"] == {"type": "json_object"}
    assert request == before


def test_native_images_cannot_introduce_file_or_network_reads():
    for value in ["https://example.com/image.png", "/private/image.png", ""]:
        with pytest.raises(ValueError):
            llama_cpp.LlamaCppRouter._openai_payload("/api/generate", {"prompt": "x", "images": [value]}, {})

def test_routine_native_dispatch_does_not_observe_evaluation_identity(monkeypatch):
    from local_ai_hub.execution_admission import generation_boundary

    native = router(monkeypatch)
    monkeypatch.setattr(backend_execution_identity, "observe_llama_cpp_identity",
                        lambda *_args, **_kwargs: pytest.fail("unexpected evaluation probe"))
    with generation_boundary(native.config, "reason", {"local_only": True, "model": "small"}):
        assert native._transport_admission("/api/generate", payload(), 100, None) is None


def test_routine_ollama_adapter_skips_native_identity_probe(monkeypatch):
    from local_ai_hub import ollama
    from local_ai_hub.execution_admission import generation_boundary

    native = router(monkeypatch)
    runtime = ollama.OllamaRuntime.__new__(ollama.OllamaRuntime)
    runtime.config, runtime.timeout, runtime.llama_cpp = native.config, 10, native
    monkeypatch.setattr(backend_execution_identity, "observe_llama_cpp_identity",
                        lambda *_args, **_kwargs: pytest.fail("unexpected evaluation probe"))
    monkeypatch.setattr(ollama, "admit_transport", lambda *_args, **_kwargs: {"stopped": True})
    with generation_boundary(runtime.config, "reason", {"local_only": True, "model": "small"}):
        assert runtime._request_stream_impl("/api/generate", payload(), None) == {"stopped": True}
