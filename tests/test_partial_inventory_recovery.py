from unittest.mock import Mock

from local_ai_hub.ollama import OllamaRuntime


def test_partial_inventory_recovers_before_full_inventory_cache_expires():
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {}
    runtime._meta_cache = {}
    runtime._meta_cache_at = {}
    runtime.request = Mock(side_effect=[
        {"complete": False, "models": [{"name": "a"}]},
        {"complete": True, "models": [{"name": "a"}, {"name": "b"}]},
    ])
    assert runtime.model_listing_inventory()["complete"] is False
    runtime._meta_cache_at["installed"] -= 1
    assert runtime.model_listing_inventory()["complete"] is True
    runtime._meta_cache_at["installed"] -= 1
    assert runtime.installed_models() == ["a", "b"]
    assert runtime.request.call_count == 2
