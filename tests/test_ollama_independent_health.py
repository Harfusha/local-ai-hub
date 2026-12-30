from unittest.mock import Mock

from local_ai_hub.ollama import OllamaRuntime


def test_ollama_online_independent_of_managed_native_router():
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime._separate_managed_ollama = Mock(return_value=True)
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.llama_cpp_managed = Mock()
    runtime.llama_cpp_managed.is_online.return_value = False
    runtime.request = Mock(return_value={"version": "0.40.16"})

    assert runtime.is_online() is True
    runtime.request.assert_called_once_with("/api/version", timeout=1.0)
    runtime.llama_cpp_managed.is_online.assert_not_called()


def test_ollama_online_does_not_infer_health_from_native_router():
    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime._separate_managed_ollama = Mock(return_value=True)
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.llama_cpp_managed = Mock()
    runtime.llama_cpp_managed.is_online.return_value = True
    runtime.request = Mock(return_value={"error": "offline"})

    assert runtime.is_online() is False
