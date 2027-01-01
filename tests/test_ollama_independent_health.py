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


def test_qualified_preprocessing_profile_reuses_one_native_status():
    for configuration, device in (
        ("_preprocessing_cpu", "none"),
        ("_preprocessing_igpu", "SYCL0"),
        ("_preprocessing_cuda", "CUDA0"),
    ):
        runtime = OllamaRuntime.__new__(OllamaRuntime)
        runtime.config = {configuration: {}}
        runtime.managed_name = "test-runtime"
        runtime._read_managed_owner = Mock(return_value=None)
        runtime._expected_managed_profile = Mock(return_value={"num_parallel": 1})
        runtime.llama_cpp_managed = Mock()
        runtime.llama_cpp_managed.current_device.return_value = device
        runtime.llama_cpp_managed.process_identity.return_value = (123, 456)
        first = {"url": "http://127.0.0.1:1234", "online": True}
        second = {"url": "http://127.0.0.1:5678", "online": False}
        runtime.llama_cpp_managed.status.side_effect = [first, second]

        result = runtime.managed_profile_status()

        assert result == {
            "managed": True, "managed_name": "test-runtime",
            "url": first["url"], "pid": 123,
            "profile_verifiable": True, "expected": {"num_parallel": 1},
            "llama_cpp": first, "qualified_device": device,
        }
        runtime.llama_cpp_managed.status.assert_called_once_with()
        runtime.llama_cpp_managed.process_identity.assert_called_once_with()
