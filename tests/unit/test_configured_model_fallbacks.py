from types import SimpleNamespace

import pytest

from local_ai_hub.services import LocalAIServices


def test_roles_do_not_authorize_model_substitution():
    service = SimpleNamespace(config={"models": {"heavy_code": "heavy", "reasoning": "reason",
                                                "fast_code": "fast", "general": "general"}})
    assert LocalAIServices._fallback_models(service, "heavy") == []


def test_explicit_fallbacks_are_ordered_bounded_and_deduplicated():
    service = SimpleNamespace(config={"models": {"primary": "heavy"}, "resilience": {
        "max_model_fallbacks": 2, "model_fallbacks": {"heavy": ["heavy", " fast", "fast", "fast", "other", "last"]}}})
    assert LocalAIServices._fallback_models(service, "heavy") == ["fast", "other"]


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


def test_preprocessing_draft_fallback_respects_retirement(monkeypatch):
    service = SimpleNamespace(config={"preprocessing": {"model": "retired", "draft_model": "draft"}})
    monkeypatch.setattr("local_ai_hub.model_retirement.is_retired_model_on_host", lambda model: model == "retired")
    assert LocalAIServices._fallback_models(service, "draft") == []
