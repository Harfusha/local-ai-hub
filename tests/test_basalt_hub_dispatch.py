from types import SimpleNamespace
import pytest
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.execution_admission import generation_boundary
from local_ai_hub.model_policy import ModelExecutionPolicy


def make_runtime(*, ready=True, configured=True):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"_execution_manifest": {}, "ollama": {"enabled": False}}
    runtime.timeout = 20
    runtime.llama_cpp = None
    runtime.model_policy = ModelExecutionPolicy({})
    calls = []
    def request(endpoint, payload, **kw):
        calls.append((endpoint, payload))
        kw["on_dispatch"](100)
        return {"done": True, "response": "ok", "_lah_provider": "basalt-cuda"}
    runtime.basalt = SimpleNamespace(supports=lambda model: model == "basalt:qwen4", ready_for_model=lambda model: ready and model == "basalt:qwen4", request_stream=request) if configured else None
    return runtime, calls


def test_owned_basalt_is_local_but_installed_scope_is_required():
    runtime, calls = make_runtime()
    payload = {"model": "basalt:qwen4", "prompt": "text", "options": {"num_ctx": 4096, "num_predict": 8}}
    no_scope = runtime._request_stream_impl("/api/generate", payload, None)
    assert no_scope["error_code"] == "execution_scope_missing" and not calls
    with generation_boundary(runtime.config, "local", {"local_only": True, "advisory_model": payload["model"]}):
        result = runtime._request_stream_impl("/api/generate", payload, None)
    assert result["response"] == "ok" and len(calls) == 1


def test_configured_but_unloaded_basalt_cannot_dispatch():
    runtime, calls = make_runtime(ready=False)
    payload = {"model": "basalt:qwen4", "prompt": "text", "options": {"num_ctx": 4096, "num_predict": 8}}
    with generation_boundary(runtime.config, "local", {"local_only": True, "advisory_model": payload["model"]}):
        result = runtime._request_stream_impl("/api/generate", payload, None)
    assert result["error_code"] == "external_dispatch_not_allowed" and not calls


def test_context_bound_for_explicit_basalt_only():
    policy = ModelExecutionPolicy({"basalt": {"enabled": True, "model": "basalt:qwen4", "context_tokens": 32768}})
    assert policy._configured_runtime_context_limit("basalt:qwen4") == 32768
    assert policy._configured_runtime_context_limit("other") is None


def test_tiered_sidecar_keeps_one_basalt_owner():
    from local_ai_hub.tiered_ollama import TieredOllamaRuntime
    runtime = object.__new__(TieredOllamaRuntime)
    runtime.config = {"basalt": {"enabled": True}, "smart_ollama": {}}
    runtime.fast = SimpleNamespace(basalt=SimpleNamespace(supports=lambda model: model == "basalt:qwen4"))
    runtime.smart = object()
    assert runtime._runtime_for_model("basalt:qwen4", "smart") == ("fast", runtime.fast, runtime.smart)
    assert runtime._smart_config()["basalt"]["enabled"] is False
    assert runtime.config["basalt"]["enabled"] is True
