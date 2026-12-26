from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.tiered_ollama import TieredOllamaRuntime


def test_resident_digest_uses_selected_route_and_single_attempt():
    calls = []
    provider = object.__new__(OllamaRuntime)
    provider.model_digest = lambda model, **options: calls.append((model, options)) or "a" * 64
    router = object.__new__(TieredOllamaRuntime)
    router._runtime_for_model = lambda model, strategy: (
        calls.append((model, strategy)) or "smart", provider, None
    )
    assert router.resident_model_digest("primary", task_strategy="smart") == "a" * 64
    assert calls == [("primary", "smart"), ("primary", {"force_refresh": True, "single_attempt": True})]
