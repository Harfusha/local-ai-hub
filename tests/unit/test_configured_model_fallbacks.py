from types import SimpleNamespace

import pytest

from local_ai_hub.services import LocalAIServices


@pytest.mark.parametrize(("models", "requested", "expected"), [
    ({"heavy_code": "heavy", "reasoning": "reason", "fast_code": "fast", "general": "general"},
     "heavy", ["reason", "fast", "general"]),
    ({"heavy_code": "shared", "reasoning": "shared", "fast_code": "fast", "general": "general"},
     "shared", ["fast", "general"]),
    ({"heavy_code": "heavy", "reasoning": "shared", "fast_code": "shared", "general": "general"},
     "shared", ["heavy", "general"]),
    ({"heavy_code": "heavy", "reasoning": "reason", "fast_code": "shared", "general": "shared"},
     "shared", []),
])
def test_configured_role_aliases_do_not_overwrite_fallbacks(models, requested, expected):
    service = SimpleNamespace(config={"models": models, "resilience": {"max_model_fallbacks": 3}})
    assert LocalAIServices._fallback_models(service, requested) == expected


def test_preprocessing_and_disabled_fallback_remain_separate():
    service = SimpleNamespace(config={
        "models": {"heavy_code": "heavy", "fast_code": "fast"},
        "preprocessing": {"model": "prep", "draft_model": "draft"},
        "resilience": {"max_model_fallbacks": 1},
    })
    assert LocalAIServices._fallback_models(service, "prep") == []
    assert LocalAIServices._fallback_models(service, "draft") == ["prep"]
    service.config["resilience"]["model_fallback_enabled"] = False
    assert LocalAIServices._fallback_models(service, "heavy") == []
