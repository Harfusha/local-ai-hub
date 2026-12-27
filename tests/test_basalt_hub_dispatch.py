from types import SimpleNamespace
import pytest
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.execution_admission import generation_boundary
from local_ai_hub.model_policy import ModelExecutionPolicy


@pytest.mark.parametrize("force_ollama", [False, True])
def test_missing_namespaced_basalt_route_never_falls_through(force_ollama):
    from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected

    runtime, calls = make_runtime(configured=False)
    model = "basalt:qwen4-35b-a3b-stq3"
    with pytest.raises(ModelPreparationAdmissionRejected, match="basalt_route_unavailable"):
        runtime.prepare_model(model)
    result = runtime._request_stream_impl("/api/generate", {"model": model, "prompt": "test"}, None,
                                          force_ollama=force_ollama)
    assert result["error_code"] == "basalt_route_unavailable"
    assert result["request_not_sent"] and result["operation_not_started"] and not calls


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
    from local_ai_hub.basalt_provider import BasaltProviderRouter

    runtime, calls = make_runtime()
    provider = SimpleNamespace(
        route=SimpleNamespace(logical_model="basalt:qwen4"),
        inventory=lambda: {"complete": True, "models": []},
        request_stream=lambda *args, **kwargs: calls.append(args),
    )
    runtime.basalt = BasaltProviderRouter([provider])
    payload = {"model": "basalt:qwen4", "prompt": "text", "options": {"num_ctx": 4096, "num_predict": 8}}
    with generation_boundary(runtime.config, "local", {"local_only": True, "advisory_model": payload["model"]}):
        result = runtime._request_stream_impl("/api/generate", payload, None)
    assert result["request_not_sent"] and result["operation_not_started"]
    assert "not scheduler-resident" in result["error"] and not calls


def test_context_bound_for_explicit_basalt_only():
    policy = ModelExecutionPolicy({"basalt": {"enabled": True, "models": {"basalt:qwen4": {}}, "context_tokens": 32768}})
    assert policy._configured_runtime_context_limit("basalt:qwen4") == 32768
    assert policy._configured_runtime_context_limit("other") is None
    legacy = ModelExecutionPolicy({"basalt": {"enabled": True, "model": "basalt:qwen4", "context_tokens": 32768}})
    assert legacy._configured_runtime_context_limit("basalt:qwen4") is None
    for entry in ({"enabled": False}, {"model": "basalt:other"}):
        invalid = ModelExecutionPolicy({"basalt": {"enabled": True, "context_tokens": 32768,
                                                  "models": {"basalt:qwen4": entry}}})
        assert invalid._configured_runtime_context_limit("basalt:qwen4") is None


def test_tiered_sidecar_keeps_one_basalt_owner():
    from local_ai_hub.tiered_ollama import TieredOllamaRuntime
    runtime = object.__new__(TieredOllamaRuntime)
    runtime.config = {"basalt": {"enabled": True}, "smart_ollama": {}}
    runtime.fast = SimpleNamespace(basalt=SimpleNamespace(supports=lambda model: model == "basalt:qwen4"))
    runtime.smart = object()
    assert runtime._runtime_for_model("basalt:qwen4", "smart") == ("fast", runtime.fast, runtime.smart)
    assert runtime._smart_config()["basalt"]["enabled"] is False
    assert runtime.config["basalt"]["enabled"] is True


def test_basalt_only_provisioned_listing_is_not_loaded_or_qualified():
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": False}, "llama_cpp": {"mode": "off"}}
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.llama_cpp = None
    runtime.basalt = SimpleNamespace(
        listing=lambda: [{"name": "basalt:qwen4", "backend": "basalt-cuda", "pack_size_bytes": 123,
                          "context_length": 32768, "qualification": "unverified", "digest": None}],
        inventory=lambda: {"complete": True, "models": []},
    )
    assert runtime.request("/api/version")["model_loaded"] is False
    assert runtime.request("/api/ps") == {"models": []}
    assert runtime.installed_models() == ["basalt:qwen4"]
    listing = runtime.model_listing_inventory()
    assert listing["complete"] is True
    assert listing["models"][0]["backend"] == "basalt-cuda"
    assert listing["models"][0]["qualification"] == "unverified"
    assert listing["models"][0]["digest"] is None


def test_basalt_listing_preserves_legacy_inventory_failure():
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": False}, "llama_cpp": {"mode": "on"}}
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.llama_cpp = SimpleNamespace(is_online=lambda: False)
    runtime.basalt = SimpleNamespace(listing=lambda: [{"name": "basalt:qwen4", "backend": "basalt-cuda", "pack_size_bytes": 123, "context_length": 32768}], inventory=lambda: {"complete": True,"models": []})
    assert runtime.installed_models() == ["basalt:qwen4"]
    assert runtime.model_listing_inventory()["complete"] is False


def test_basalt_show_uses_only_exact_native_metadata_without_loading():
    runtime=object.__new__(OllamaRuntime)
    runtime.config={"ollama":{"enabled":False}}
    runtime.basalt=SimpleNamespace(supports=lambda model:model=="basalt:qwen4",
        model_capability_metadata=lambda model:{"model":model,"capabilities":[],"capabilities_complete":False})
    result=runtime.request("/api/show",{"name":"basalt:qwen4"})
    assert result["capabilities"]==[] and not result["capabilities_complete"]
    assert runtime.request("/api/show",{"name":"basalt:qwen4","model":"foreign"})["error"]
