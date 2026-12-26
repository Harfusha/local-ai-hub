from types import SimpleNamespace

import pytest

from local_ai_hub.http_ollama_compat import ps_response, show_response
from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize("response", [{}, {"success": True}, {"model": "name", "capabilities": []}])
def test_show_does_not_promote_transport_success_to_metadata(response):
    runtime = SimpleNamespace(request=lambda *args, **kwargs: response, model_digest=lambda *args, **kwargs: "a" * 64)
    status, result = show_response(runtime, "name")
    assert status == 502
    assert result["error_code"] == "model_metadata_unavailable"


def test_show_accepts_real_cold_model_metadata_without_loading():
    runtime = SimpleNamespace(request=lambda *args, **kwargs: {"details": {"format": "gguf"}},
                              model_digest=lambda *args, **kwargs: "a" * 64)
    status, result = show_response(runtime, "name")
    assert status == 200 and result["identity_available"] is True


def test_show_does_not_promote_unverified_provider_digest():
    runtime = SimpleNamespace(request=lambda *args, **kwargs: {
        "details": {"format": "gguf"}, "digest": "b" * 64,
    }, model_digest=lambda *args, **kwargs: None)
    status, result = show_response(runtime, "name")
    assert status == 200 and result["digest"] is None and result["identity_available"] is False


def test_managed_cold_show_uses_installed_identity_without_runner():
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"llama_cpp": {"mode": "on", "backend": "cuda", "lazy_load_models": True,
                                    "managed_model_logicals": ["cold"], "models": {"cold": {}}}}
    rows = [{"name": "cold", "backend": "llama.cpp-cuda", "digest": "a" * 64, "context_length": 8192}]
    runtime.llama_cpp_managed = SimpleNamespace(lazy_model_listing=lambda: list(rows))
    runtime.llama_cpp = SimpleNamespace(model_capabilities=lambda *_: pytest.fail("runner queried"))
    status, result = show_response(runtime, "cold")
    assert status == 200 and result["digest"] == "a" * 64
    assert result["details"]["configured_context_length"] == 8192
    assert "loaded_context_length" not in result["details"]
    assert "capabilities" not in result
    rows.clear()
    assert runtime.model_digest("cold", force_refresh=True) is None
    assert runtime.request("/api/show", {"model": "cold"})["status_code"] == 404


def test_mixed_inventory_does_not_replace_native_identity_with_ollama_alias():
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"llama_cpp": {"mode": "on", "backend": "cuda", "lazy_load_models": True,
                                    "managed_model_logicals": ["cold"], "models": {"cold": {}}}}
    runtime._meta_cache, runtime._meta_cache_at = {}, {}
    runtime.request = lambda *a, **k: {"models": [{"name": "cold", "digest": "b" * 64},
                                                  {"name": "other", "digest": "c" * 64}]}
    runtime.llama_cpp_managed = SimpleNamespace(lazy_model_listing=lambda: [
        {"name": "cold", "backend": "llama.cpp-cuda", "size": 123, "digest": "a" * 64, "context_length": 8192}])
    inventory = runtime.model_listing_inventory()
    rows = {row["name"]: row for row in inventory["models"]}
    assert inventory["complete"] is True
    assert rows["cold"]["digest"] == "a" * 64 and rows["cold"]["size_bytes"] == 123
    assert rows["other"]["digest"] == "c" * 64


@pytest.mark.parametrize("size,vram,cpu", [(100, 101, None), (100, True, None),
                                           (0, 0, 0), (100, 60, 50)])
def test_ps_rejects_impossible_observed_placement(size, vram, cpu):
    row = {"name": "name", "digest": "a" * 64, "context_length": 4096,
           "placement_observed": True, "size_bytes": size, "vram_bytes": vram, "cpu_bytes": cpu}
    runtime = SimpleNamespace(loaded_model_inventory=lambda **kwargs: {"complete": True, "models": [row]},
                              model_listing_digest=lambda *args: "a" * 64)
    status, result = ps_response(runtime)
    assert status == 200
    projected = result["models"][0]
    assert projected["identity_state"] == "verified"
    assert projected["placement_observed"] is False
    assert projected["size"] is None and projected["size_vram"] is None
