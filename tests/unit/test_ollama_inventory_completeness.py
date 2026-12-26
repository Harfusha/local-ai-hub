from unittest.mock import Mock

import pytest

from local_ai_hub.ollama_models import OllamaModelsMixin


def test_duplicate_ollama_identity_is_not_complete():
    runtime = object.__new__(OllamaModelsMixin)
    runtime.config = {"ollama": {"enabled": True}}
    runtime.base_url = "http://127.0.0.1:11434"
    runtime.request = lambda *_args, **_kwargs: {
        "models": [{"name": "example", "digest": "a"}, {"name": "example:latest", "digest": "b"}],
    }
    result = runtime.loaded_model_inventory(include_llama=False, include_basalt=False)
    assert result["complete"] is False
    assert result["backends"]["ollama"]["complete"] is False
    assert result["models"] == []
    assert any("duplicate" in error for error in result["errors"].values())


def test_distinct_ollama_aliases_can_share_a_digest():
    runtime = object.__new__(OllamaModelsMixin)
    runtime.config = {"ollama": {"enabled": True}}
    runtime.base_url = "http://127.0.0.1:11434"
    runtime.request = lambda *_args, **_kwargs: {
        "models": [{"name": "one", "digest": "a"}, {"name": "two", "digest": "a"}],
    }
    result = runtime.loaded_model_inventory(include_llama=False, include_basalt=False)
    assert result["complete"] is True
    assert len(result["models"]) == 2


@pytest.mark.parametrize("change", ["endpoint", "digest", "unknown", "none"])
def test_unload_rechecks_inventory_identity(change):
    runtime = object.__new__(OllamaModelsMixin)
    runtime.config = {"ollama": {"enabled": True}}
    runtime.base_url = "http://127.0.0.1:11434"
    row = {"name": "example", "backend": "ollama", "endpoint_id": runtime.base_url, "digest": "a"}
    runtime.request = Mock(return_value={"models": [{"name": "example", "digest": "b" if change == "digest" else "a"}]})
    runtime._request_stream_tracked = Mock(return_value={"done_reason": "unload"})
    runtime._invalidate_loaded_cache = Mock()
    runtime._confirm_mixed_fallback_unloaded = Mock(return_value=True)
    if change == "endpoint":
        row["endpoint_id"] = "http://127.0.0.1:11435"
    if change == "unknown":
        row.pop("digest")
    assert runtime.unload_inventory_model(row) is (change == "none")
    assert runtime._request_stream_tracked.call_count == int(change == "none")
