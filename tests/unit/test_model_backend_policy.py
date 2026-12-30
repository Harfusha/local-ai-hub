from types import SimpleNamespace
from unittest.mock import patch

import pytest

from local_ai_hub.config import ConfigError, validate_config
from local_ai_hub.llama_cpp import LlamaCppRouter
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime
from local_ai_hub.managed_routes import require_non_vulkan_model_backend
from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize("settings", [
    {"llama_cpp": {"backend": "vulkan"}},
    {"llama_cpp": {"backend": "Vulkan"}},
    {"ollama": {"enable_vulkan": True}},
    {"ollama": {"enable_vulkan": "false"}},
    {"ollama": {"llm_library": "vulkan"}},
    {"ollama": {"llm_library": "Vulkan_v1"}},
])
def test_explicit_vulkan_settings_are_rejected_before_provider_setup(settings):
    with pytest.raises(ConfigError, match="Vulkan|vulkan"):
        validate_config({"local_ai_hub": {"config_schema_version": 1}, **settings})
    for provider in (LlamaCppManagedRuntime, LlamaCppRouter, OllamaRuntime):
        with pytest.raises(ValueError, match="Vulkan|vulkan"):
            provider(settings)


@pytest.mark.parametrize("settings", [
    {}, {"llama_cpp": {"backend": "auto"}}, {"llama_cpp": {"backend": "cuda"}},
    {"ollama": {"enable_vulkan": False}},
    {"ollama": {"llm_library": "cpu"}}, {"ollama": {"llm_library": "cuda_v12"}},
    {"ollama": {"llm_library": "rocm"}},
])
def test_other_backend_declarations_are_unchanged(settings):
    require_non_vulkan_model_backend(settings)


def test_managed_ollama_does_not_inherit_vulkan_and_checks_before_stop(monkeypatch):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {}, "scheduler": {}}
    runtime.base_url = "http://127.0.0.1:11434"
    monkeypatch.setenv("OLLAMA_VULKAN", "1")
    monkeypatch.setenv("OLLAMA_LLM_LIBRARY", "Vulkan")
    with patch.object(runtime, "_startup_online", return_value=False), \
         patch.object(runtime, "_stop_managed_server_locked") as stop, \
         patch("local_ai_hub.ollama.popen_managed") as launch:
        with pytest.raises(ValueError, match="Vulkan"):
            runtime._start_managed_server_locked()
        stop.assert_not_called()
        launch.assert_not_called()
    runtime.config["ollama"]["llm_library"] = "cpu"
    environment = runtime._configured_environment()
    assert "OLLAMA_VULKAN" not in environment
    assert environment["OLLAMA_LLM_LIBRARY"] == "cpu"
    assert __import__("os").environ["OLLAMA_VULKAN"] == "1"
    assert __import__("os").environ["OLLAMA_LLM_LIBRARY"] == "Vulkan"


def test_vulkan_is_not_a_valid_required_managed_device():
    route = LlamaCppRouter({}, managed_runtime=SimpleNamespace(
        _port_and_url=lambda: (8080, "http://127.0.0.1:8080"),
        current_device=lambda: "Vulkan0",
    ))
    with patch.object(route, "_entry", return_value=({}, "http://127.0.0.1:8080")):
        assert not route._required_route_matches_device("model", "Vulkan0")
    for device in ("CUDA0", "SYCL0"):
        route.managed_runtime.current_device = lambda: device
        with patch.object(route, "_entry", return_value=({}, "http://127.0.0.1:8080")):
            assert route._required_route_matches_device("model", device)
